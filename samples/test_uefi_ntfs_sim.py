import os
import uuid
import sys
import logging
from FATtools import Volume, mkfat
from FATtools.gptutils import GPT, GPT_Partition
from FATtools import partutils

# Simulation of creating a UEFI:NTFS style bootable disk
# Layout:
# Partition 1: exFAT (Large, holds Windows ISO files)
# Partition 2: FAT (Small, holds UEFI:NTFS bootloader)

# GUIDs
GUID_EFI = uuid.UUID('C12A7328-F81F-11D2-BA4B-00A0C93EC93B')
GUID_BASIC_DATA = uuid.UUID('EBD0A0A2-B9E5-4433-87C0-68B6B72699C7')

def create_disk(path, size_mb=1024):
    if not os.path.exists(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path))

    size_bytes = size_mb * 1024 * 1024
    with open(path, 'wb') as f:
        f.truncate(size_bytes)
    print(f"Created disk {path} ({size_mb} MB)")
    return size_bytes

def partition_disk(path, total_size_bytes):
    sector_size = 512
    disk = Volume.vopen(path, 'r+b', 'disk')

    # Protective MBR
    mbr = partutils.MBR(None, disksize=disk.size, sector=sector_size)
    mbr.setpart(0, 1, min((disk.size // sector_size) - 1, 0xFFFFFFFF))
    mbr.partitions[0].bType = 0xEE
    disk.seek(0)
    disk.write(mbr.pack(sector_size))

    # GPT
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

    # Partition 1: Main Data (exFAT) - Takes most space, leaving ~50MB at end
    boot_part_size_mb = 50
    boot_part_sectors = (boot_part_size_mb * 1024 * 1024) // sector_size

    start_lba_1 = gpt.u64FirstUsableLBA
    end_lba_1 = gpt.u64LastUsableLBA - boot_part_sectors - 1 # Leave gap?
    # Ensure alignment?
    # Let's simple math:
    # Part 2 starts at LastUsable - boot_part_sectors + 1
    start_lba_2 = gpt.u64LastUsableLBA - boot_part_sectors + 1
    end_lba_2 = gpt.u64LastUsableLBA

    end_lba_1 = start_lba_2 - 1

    print(f"Partition 1 (Data): LBA {start_lba_1} - {end_lba_1} ({(end_lba_1-start_lba_1+1)*sector_size/1024/1024:.2f} MB)")
    print(f"Partition 2 (Boot): LBA {start_lba_2} - {end_lba_2} ({(end_lba_2-start_lba_2+1)*sector_size/1024/1024:.2f} MB)")

    # Part 1: exFAT
    gpt.setpart(0, start_lba_1, end_lba_1 - start_lba_1 + 1, "Main Data")
    gpt.partitions[0].sPartitionTypeGUID = GUID_BASIC_DATA.bytes_le
    gpt.partitions[0].sPartitionGUID = uuid.uuid4().bytes_le

    # Part 2: FAT (UEFI:NTFS)
    gpt.setpart(1, start_lba_2, end_lba_2 - start_lba_2 + 1, "UEFI:NTFS")
    gpt.partitions[1].sPartitionTypeGUID = GUID_EFI.bytes_le # Should be ESP
    gpt.partitions[1].sPartitionGUID = uuid.uuid4().bytes_le

    # Write GPT
    header = gpt.pack(sector_size)
    disk.seek(gpt.u64PartitionEntryLBA * sector_size)
    disk.write(gpt.raw_partitions)
    disk.seek(gpt.u64MyLBA * sector_size)
    disk.write(header)

    # Backup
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

    return ((end_lba_1 - start_lba_1 + 1) * sector_size, (end_lba_2 - start_lba_2 + 1) * sector_size)

def format_disk(path, size1, size2):
    print("Formatting partitions...")

    # Part 1: exFAT
    vf1 = Volume.vopen(path, 'r+b', 'partition0')
    mkfat.exfat_mkfs(vf1, size1)
    vf1.close()

    # Part 2: FAT (likely FAT16 or FAT12 for small size, FAT32 if enough clusters)
    # 50MB is borderline for FAT32 but mkfat handles it.
    vf2 = Volume.vopen(path, 'r+b', 'partition1')
    # mkfat.fat_mkfs(vf2, size2, params={'fat_bits': 32}) # Force FAT32 if possible?
    # Or let auto-detect
    mkfat.fat_mkfs(vf2, size2)
    vf2.close()
    print("Formatted.")

def populate_content(path):
    print("Populating content...")

    # Part 1 (exFAT): Windows ISO content
    part1 = Volume.vopen(path, 'r+b', 'partition0')
    fs1 = part1.open()

    # Simulate Windows ISO structure
    fs1.create('setup.exe').write(b'Simulated Setup.exe')
    fs1.create('autorun.inf').write(b'[autorun]\nopen=setup.exe')

    src = fs1.mkdir('sources')
    src.create('boot.wim').write(b'Simulated boot.wim')
    src.create('install.wim').write(b'Simulated install.wim (Large file)')

    # Windows also has EFI folder usually
    efi = fs1.mkdir('EFI')
    boot = efi.mkdir('BOOT')
    boot.create('BOOTX64.EFI').write(b'Windows Bootloader')

    fs1.close()
    part1.close()

    # Part 2 (FAT): UEFI:NTFS content
    part2 = Volume.vopen(path, 'r+b', 'partition1')
    fs2 = part2.open()

    efi2 = fs2.mkdir('EFI')
    boot2 = efi2.mkdir('BOOT')
    # This is the UEFI:NTFS loader
    boot2.create('BOOTX64.EFI').write(b'UEFI:NTFS Loader Binary')

    # Rufus directory with drivers
    rufus = efi2.mkdir('Rufus')
    rufus.create('ntfs_x64.efi').write(b'NTFS Driver')
    rufus.create('exfat_x64.efi').write(b'exFAT Driver')

    fs2.close()
    part2.close()
    print("Content populated.")

def verify_and_modify(path):
    print("Verifying and modifying...")

    # Check Part 1
    part1 = Volume.vopen(path, 'r+b', 'partition0')
    fs1 = part1.open()
    root_items = fs1.listdir()
    print(f"Part 1 Root: {root_items}")
    if 'setup.exe' not in root_items:
        raise Exception("setup.exe missing on Part 1")

    # Add a file
    fs1.create('extra_data.dat').write(b'Extra Data')
    fs1.close()
    part1.close()

    # Check Part 2
    part2 = Volume.vopen(path, 'r+b', 'partition1')
    fs2 = part2.open()
    # Check if UEFI/BOOT exists
    efi = fs2.opendir('EFI')
    boot = efi.opendir('BOOT')
    if 'BOOTX64.EFI' not in boot.listdir():
        raise Exception("BOOTX64.EFI missing on Part 2")

    # Add a file
    fs2.create('version.txt').write(b'v1.0')
    fs2.close()
    part2.close()
    print("Verified and Modified.")

def final_verify(path):
    print("Final Verification...")

    part1 = Volume.vopen(path, 'r+b', 'partition0')
    fs1 = part1.open()
    if 'extra_data.dat' not in fs1.listdir():
        raise Exception("extra_data.dat missing on Part 1")
    fs1.close()
    part1.close()

    part2 = Volume.vopen(path, 'r+b', 'partition1')
    fs2 = part2.open()
    if 'version.txt' not in fs2.listdir():
        raise Exception("version.txt missing on Part 2")
    fs2.close()
    part2.close()
    print("Final Verify OK.")

def main():
    disk_path = 't/uefi_ntfs_test.img'

    try:
        total_size = create_disk(disk_path)
        s1, s2 = partition_disk(disk_path, total_size)

        format_disk(disk_path, s1, s2)
        populate_content(disk_path)

        # Cycle 1
        verify_and_modify(disk_path)

        # Cycle 2
        final_verify(disk_path)

        print("\nSUCCESS: UEFI:NTFS simulation test passed.")

    except Exception as e:
        print(f"\nFAILURE: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == '__main__':
    main()
