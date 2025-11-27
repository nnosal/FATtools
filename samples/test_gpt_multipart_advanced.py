import os
import uuid
import sys
from FATtools import Volume, mkfat
from FATtools.gptutils import GPT, GPT_Partition
from FATtools import partutils
import shutil

# Advanced test for multi-partition GPT (FAT32 + exFAT) with mount/unmount cycles.

def create_disk_image(disk_path):
    # Ensure directory exists
    if not os.path.exists(os.path.dirname(disk_path)):
        os.makedirs(os.path.dirname(disk_path))

    # 1. Create a disk image (e.g. 1GB)
    total_size = 1024 * 1024 * 1024 # 1GB
    with open(disk_path, 'wb') as f:
        f.truncate(total_size)

    print(f"Created disk image {disk_path} of size {total_size}")

    # 2. Open disk as Volume
    disk = Volume.vopen(disk_path, 'r+b', 'disk')
    sector_size = 512

    # 3. Create GPT partition table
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
    gpt.parse(gpt.raw_partitions)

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
    header = gpt.pack(sector_size)
    disk.seek(gpt.u64PartitionEntryLBA * sector_size)
    disk.write(gpt.raw_partitions)
    disk.seek(gpt.u64MyLBA * sector_size)
    disk.write(header)

    # Backup GPT
    disk.seek((gpt.u64LastUsableLBA + 1) * sector_size)
    disk.write(gpt.raw_partitions)

    gpt_backup = GPT(gpt.pack(sector_size))
    gpt_backup.u64MyLBA = gpt.u64AlternateLBA
    gpt_backup.u64AlternateLBA = gpt.u64MyLBA
    gpt_backup.dwPartitionEntryArrayCRC32 = gpt.dwPartitionEntryArrayCRC32
    gpt_backup.raw_partitions = gpt.raw_partitions

    disk.seek(gpt.u64AlternateLBA * sector_size)
    disk.write(gpt_backup.pack(sector_size))

    disk.close()
    print("Partition table created.")
    return (end_lba_efi - start_lba + 1) * sector_size, (end_lba_data - start_lba_data + 1) * sector_size

def format_partitions(disk_path, efi_size, data_size):
    print("Formatting partitions...")
    # Format EFI
    vf = Volume.vopen(disk_path, 'r+b', 'partition0')
    mkfat.fat_mkfs(vf, efi_size)
    vf.close()

    # Format DATA
    vf = Volume.vopen(disk_path, 'r+b', 'partition1')
    mkfat.exfat_mkfs(vf, data_size)
    vf.close()
    print("Formatted.")

def write_initial_data(disk_path):
    print("Writing initial data...")

    # EFI Partition
    part0 = Volume.vopen(disk_path, 'r+b', 'partition0')
    fs0 = part0.open()
    fs0.mkdir("EFI")
    fs0.close()
    part0.close()

    # DATA Partition
    part1 = Volume.vopen(disk_path, 'r+b', 'partition1')
    fs1 = part1.open()

    f = fs1.create("test.txt")
    f.write(b"Initial content")
    f.close()

    subdir = fs1.mkdir("a")
    f2 = subdir.create("test2.txt")
    f2.write(b"Content in subdir")
    f2.close()

    fs1.close()
    part1.close()
    print("Initial data written.")

def verify_initial_data(disk_path):
    print("Verifying initial data...")

    # EFI
    part0 = Volume.vopen(disk_path, 'r+b', 'partition0')
    fs0 = part0.open()
    items0 = fs0.listdir()
    if "EFI" not in items0:
        raise Exception("EFI directory missing in partition 0")
    fs0.close()
    part0.close()

    # DATA
    part1 = Volume.vopen(disk_path, 'r+b', 'partition1')
    fs1 = part1.open()
    items1 = fs1.listdir()
    if "test.txt" not in items1 or "a" not in items1:
        raise Exception(f"Missing items in partition 1: {items1}")

    f = fs1.open("test.txt")
    if f.read() != b"Initial content":
         raise Exception("test.txt content mismatch")
    f.close()

    subdir = fs1.opendir("a")
    f2 = subdir.open("test2.txt")
    if f2.read() != b"Content in subdir":
         raise Exception("a/test2.txt content mismatch")
    f2.close()

    fs1.close()
    part1.close()
    print("Initial data verified.")

def write_more_data(disk_path):
    print("Writing MORE data...")

    # EFI
    part0 = Volume.vopen(disk_path, 'r+b', 'partition0')
    fs0 = part0.open()
    efi_dir = fs0.opendir("EFI")
    f = efi_dir.create("boot.efi")
    f.write(b"Fake EFI Boot")
    f.close()
    fs0.close()
    part0.close()

    # DATA
    part1 = Volume.vopen(disk_path, 'r+b', 'partition1')
    fs1 = part1.open()
    f = fs1.create("second.txt")
    f.write(b"Second file")
    f.close()
    fs1.close()
    part1.close()
    print("More data written.")

def verify_all_data(disk_path):
    print("Verifying ALL data...")

    # EFI
    part0 = Volume.vopen(disk_path, 'r+b', 'partition0')
    fs0 = part0.open()
    items0 = fs0.listdir()
    print(f"Part0 root: {items0}")

    efi_dir = fs0.opendir("EFI")
    efi_items = efi_dir.listdir()
    print(f"Part0 EFI/: {efi_items}")

    if "boot.efi" not in efi_items:
        raise Exception("boot.efi missing in EFI")

    f = efi_dir.open("boot.efi")
    if f.read() != b"Fake EFI Boot":
         raise Exception("boot.efi content mismatch")
    f.close()

    fs0.close()
    part0.close()

    # DATA
    part1 = Volume.vopen(disk_path, 'r+b', 'partition1')
    fs1 = part1.open()
    items1 = fs1.listdir()
    print(f"Part1 root: {items1}")

    if "second.txt" not in items1:
        raise Exception("second.txt missing")

    f = fs1.open("second.txt")
    if f.read() != b"Second file":
         raise Exception("second.txt content mismatch")
    f.close()

    # Re-verify initial data too
    f = fs1.open("test.txt")
    if f.read() != b"Initial content":
         raise Exception("test.txt content mismatch")
    f.close()

    fs1.close()
    part1.close()
    print("All data verified.")


def main():
    disk_path = 't/advanced_disk.img'

    try:
        efi_size, data_size = create_disk_image(disk_path)
        format_partitions(disk_path, efi_size, data_size)

        write_initial_data(disk_path)
        verify_initial_data(disk_path)

        write_more_data(disk_path)
        verify_all_data(disk_path)

        print("\n*** TEST PASSED ***")

    except Exception as e:
        print(f"\n*** TEST FAILED: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == '__main__':
    main()
