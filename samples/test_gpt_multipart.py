import os
import uuid
from FATtools import Volume, mkfat
from FATtools.gptutils import GPT, GPT_Partition
from FATtools import partutils
import shutil

# This script attempts to reproduce the issue described:
# "generated exfat disk file is not correct when it comes to advanced usage based on multi partition"

def reproduce_issue():
    disk_path = 't/repro_disk.img'

    # Ensure directory exists
    if not os.path.exists('t'):
        os.makedirs('t')

    # 1. Create a disk image (e.g. 1GB)
    total_size = 1024 * 1024 * 1024 # 1GB
    with open(disk_path, 'wb') as f:
        f.truncate(total_size)

    print(f"Created disk image {disk_path} of size {total_size}")

    # 2. Open disk as Volume
    disk = Volume.vopen(disk_path, 'r+b', 'disk')
    sector_size = 512

    # 3. Create GPT partition table
    # Using manual GPT creation similar to DiskBuilder.py/DiskBuilder2.py logic
    # or using partutils.partition which seems to be able to create one?
    # But DiskBuilder creates a specific multi-partition setup.

    # Let's use the logic from DiskBuilder2.py to create partitions
    # We want:
    # - EFI partition (FAT32, small)
    # - Data partition (exFAT, larger)

    # Create protective MBR
    mbr = partutils.MBR(None, disksize=disk.size, sector=sector_size)
    mbr.setpart(0, 1, min((disk.size // sector_size) - 1, 0xFFFFFFFF))
    mbr.partitions[0].bType = 0xEE
    disk.seek(0)
    disk.write(mbr.pack(sector_size))

    # Create GPT
    gpt = GPT(None)
    gpt.sEFISignature = b'EFI PART'
    gpt.dwRevision = 0x10000
    gpt.dwHeaderSize = 92
    gpt.dwNumberOfPartitionEntries = 128
    gpt.dwSizeOfPartitionEntry = 128
    gpt.u64DiskGUID = uuid.uuid4().bytes_le
    gpt.u64MyLBA = 1
    gpt.u64AlternateLBA = (disk.size // sector_size) - 1
    gpt.u64PartitionEntryLBA = 2

    part_table_sectors = (gpt.dwNumberOfPartitionEntries * gpt.dwSizeOfPartitionEntry) // sector_size
    gpt.u64FirstUsableLBA = gpt.u64PartitionEntryLBA + part_table_sectors
    gpt.u64LastUsableLBA = gpt.u64AlternateLBA - part_table_sectors - 1

    gpt.raw_partitions = bytearray(gpt.dwNumberOfPartitionEntries * gpt.dwSizeOfPartitionEntry)
    gpt.partitions = []
    gpt.parse(gpt.raw_partitions) # Initialize partitions list properly

    # Add EFI Partition (FAT32, 100MB)
    start_lba = gpt.u64FirstUsableLBA
    size_mb_efi = 100
    size_sectors_efi = (size_mb_efi * 1024 * 1024) // sector_size
    end_lba_efi = start_lba + size_sectors_efi - 1

    gpt.setpart(0, start_lba, end_lba_efi - start_lba + 1, "EFI")
    gpt.partitions[0].sPartitionTypeGUID = uuid.UUID('C12A7328-F81F-11D2-BA4B-00A0C93EC93B').bytes_le
    gpt.partitions[0].sPartitionGUID = uuid.uuid4().bytes_le

    # Add Data Partition (exFAT, 200MB)
    start_lba_data = end_lba_efi + 1
    size_mb_data = 200
    size_sectors_data = (size_mb_data * 1024 * 1024) // sector_size
    end_lba_data = start_lba_data + size_sectors_data - 1

    gpt.setpart(1, start_lba_data, end_lba_data - start_lba_data + 1, "DATA")
    gpt.partitions[1].sPartitionTypeGUID = uuid.UUID('EBD0A0A2-B9E5-4433-87C0-68B6B72699C7').bytes_le
    gpt.partitions[1].sPartitionGUID = uuid.uuid4().bytes_le

    # Write GPT
    header = gpt.pack(sector_size) # Pack first to update raw_partitions
    disk.seek(gpt.u64PartitionEntryLBA * sector_size)
    disk.write(gpt.raw_partitions)
    disk.seek(gpt.u64MyLBA * sector_size)
    disk.write(header)

    # Backup GPT
    disk.seek((gpt.u64LastUsableLBA + 1) * sector_size)
    disk.write(gpt.raw_partitions)

    # Create backup GPT Header
    gpt_backup = GPT(gpt.pack(sector_size)) # This creates a copy but also recalculates CRCs based on current gpt buffer.
    # We need to manually fix it for backup location
    gpt_backup.u64MyLBA = gpt.u64AlternateLBA
    gpt_backup.u64AlternateLBA = gpt.u64MyLBA
    gpt_backup.dwPartitionEntryArrayCRC32 = gpt.dwPartitionEntryArrayCRC32 # Assuming raw_partitions is same
    gpt_backup.raw_partitions = gpt.raw_partitions # Need to assign raw_partitions so pack() can calc CRC

    disk.seek(gpt.u64AlternateLBA * sector_size)
    disk.write(gpt_backup.pack(sector_size))

    disk.close()
    print("Partition table created.")

    # 4. Format EFI as FAT32
    print("Formatting EFI (Partition 0) as FAT32...")
    try:
        vf = Volume.vopen(disk_path, 'r+b', 'partition0')
        mkfat.fat_mkfs(vf, (end_lba_efi - start_lba + 1) * sector_size)
        vf.close()
        print("EFI Formatted.")
    except Exception as e:
        print(f"Failed to format EFI: {e}")
        #raise

    # 5. Format DATA as exFAT
    print("Formatting DATA (Partition 1) as exFAT...")
    try:
        vf = Volume.vopen(disk_path, 'r+b', 'partition1')
        size_bytes_data = (end_lba_data - start_lba_data + 1) * sector_size
        print(f"Partition 1 size: {size_bytes_data} bytes")

        # This calls mkfat.exfat_mkfs
        ret = mkfat.exfat_mkfs(vf, size_bytes_data)
        if ret != 0:
            print(f"exfat_mkfs returned error code: {ret}")
        vf.close()
        print("DATA Formatted.")
    except Exception as e:
        print(f"Failed to format DATA: {e}")
        #raise

    # 6. Verify DATA partition
    print("Verifying DATA partition...")
    try:
        # Re-open the partition and try to read root dir
        part = Volume.vopen(disk_path, 'r+b', 'partition1')
        print("Opened partition1 successfully.")

        vf = part.open() # Open filesystem

        # List directory (should be empty but succeed)
        items = vf.listdir()
        print(f"Root directory items: {items}")

        # Try to write a file
        print("Writing test file...")
        f = vf.create('test.txt')
        f.write(b'Hello World')
        f.close()

        items_after = vf.listdir()
        print(f"Root directory items after write: {items_after}")

        if 'test.txt' not in items_after:
            print("ERROR: test.txt not found!")

        vf.close() # Closes partition too
        print("Verification finished.")

    except Exception as e:
        print(f"Verification FAILED: {e}")
        import traceback
        traceback.print_exc()

if __name__ == '__main__':
    reproduce_issue()
