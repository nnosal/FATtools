import os
import uuid
import sys
from FATtools import Volume, mkfat
from FATtools.gptutils import GPT, GPT_Partition
from FATtools import partutils

# Test integrating real UEFI:NTFS boot image

GUID_EFI = uuid.UUID('C12A7328-F81F-11D2-BA4B-00A0C93EC93B')
GUID_BASIC_DATA = uuid.UUID('EBD0A0A2-B9E5-4433-87C0-68B6B72699C7')

def create_disk(path, uefi_img_path):
    if not os.path.exists(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path))

    # Read UEFI image size
    uefi_size = os.path.getsize(uefi_img_path)
    print(f"UEFI Image size: {uefi_size} bytes")

    # 1. Create a disk image (e.g. 1GB)
    total_size = 1024 * 1024 * 1024 # 1GB
    with open(path, 'wb') as f:
        f.truncate(total_size)
    print(f"Created disk {path}")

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

    # Partition 2 (Boot): At the end, size of uefi_img
    # Ensure it's sector aligned (it is 1MB, so yes)
    boot_sectors = (uefi_size + sector_size - 1) // sector_size

    end_lba_2 = gpt.u64LastUsableLBA
    start_lba_2 = end_lba_2 - boot_sectors + 1

    # Partition 1 (Data): Rest
    start_lba_1 = gpt.u64FirstUsableLBA
    end_lba_1 = start_lba_2 - 1

    print(f"Part 1: {start_lba_1}-{end_lba_1}")
    print(f"Part 2: {start_lba_2}-{end_lba_2}")

    gpt.setpart(0, start_lba_1, end_lba_1 - start_lba_1 + 1, "Windows Data")
    gpt.partitions[0].sPartitionTypeGUID = GUID_BASIC_DATA.bytes_le
    gpt.partitions[0].sPartitionGUID = uuid.uuid4().bytes_le

    gpt.setpart(1, start_lba_2, end_lba_2 - start_lba_2 + 1, "UEFI:NTFS")
    gpt.partitions[1].sPartitionTypeGUID = GUID_EFI.bytes_le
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

    return (end_lba_1 - start_lba_1 + 1) * sector_size

def apply_images(disk_path, uefi_img_path, data_size):
    print("Applying images...")

    # 1. Format Part 1 as exFAT
    print("Formatting Part 1 as exFAT...")
    vf1 = Volume.vopen(disk_path, 'r+b', 'partition0')
    mkfat.exfat_mkfs(vf1, data_size)
    vf1.close()

    # 2. Write Part 2 (DD)
    print("Writing UEFI image to Part 2...")
    # Read image
    with open(uefi_img_path, 'rb') as f:
        img_data = f.read()

    part2 = Volume.vopen(disk_path, 'r+b', 'partition1') # Opens partition object
    part2.seek(0)
    part2.write(img_data)
    part2.close()

    print("Images applied.")

def verify_disk(disk_path):
    print("Verifying disk...")

    # Verify Part 1 (exFAT)
    part1 = Volume.vopen(disk_path, 'r+b', 'partition0')
    fs1 = part1.open()
    fs1.create('test.txt').write(b'Windows Files Here')
    if 'test.txt' not in fs1.listdir():
        raise Exception("Part 1 verification failed")
    fs1.close()
    part1.close()

    # Verify Part 2 (FAT from image)
    part2 = Volume.vopen(disk_path, 'r+b', 'partition1')
    fs2 = part2.open() # This should detect FAT filesystem from the DD'd image
    print(f"Part 2 files: {fs2.listdir()}")

    # Check for known files in uefi-ntfs.img
    efi = fs2.opendir('EFI')
    boot = efi.opendir('BOOT')
    items = boot.listdir()
    print(f"EFI/BOOT content: {items}")
    # Should contain BOOTX64.EFI or similar
    if not any(x.upper().endswith('.EFI') for x in items):
        raise Exception("No EFI binaries found in Part 2")

    fs2.close()
    part2.close()
    print("Verification passed.")

def download_uefi_ntfs_img(path):
    import urllib.request
    url = "https://github.com/pbatard/rufus/raw/master/res/uefi/uefi-ntfs.img"
    print(f"Downloading {url} to {path}...")
    try:
        urllib.request.urlretrieve(url, path)
        print("Download complete.")
    except Exception as e:
        print(f"Error downloading: {e}")
        raise

def main():
    disk_path = 't/win_installer.img'
    uefi_img = 'samples/uefi-ntfs.img'

    try:
        if not os.path.exists(uefi_img):
            download_uefi_ntfs_img(uefi_img)

        data_size = create_disk(disk_path, uefi_img)
        apply_images(disk_path, uefi_img, data_size)
        verify_disk(disk_path)
        print("\nSUCCESS: Real UEFI:NTFS test passed.")

    except Exception as e:
        print(f"\nFAILURE: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == '__main__':
    main()
