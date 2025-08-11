#!/usr/bin/env bash
img="image5.img"
test -f $img || { echo "Not exist.. create it..." && fattools mkvdisk -s 32M --large-sectors $img -f && fattools mkfat -t exfat -p gpt $img; }
sudo apt-get update -y && sudo apt-get install -y exfat-fuse exfatprogs parted fdisk gdisk sleuthkit kpartx kmod
sudo losetup -D && sudo umount /mnt || true
echo "---DEBUG:START---"
fdisk -l $img && gdisk -l $img && parted -s $img print
mmls -vaB $img
echo "---DEBUG:END---"
# This script sets up a mount point for an exFAT filesystem and mounts it.
# Ensure the mount point directory exists
sudo mkdir -p /mnt
# Set up the loop device for the image file
sudo losetup -fP --show --offset=$((2048*512)) $img
# Mount the exFAT filesystem
sudo mount -t exfat-fuse /dev/loop7 /mnt && ls -al /mnt && echo "2" > /mnt/2.txt && ls -al /mnt
# Check the mount status
mount | grep /mnt
echo "OK"? && read
# Unmount the filesystem and clean up
sudo umount /mnt
sudo losetup -D
echo "Unmounted and cleaned up loop devices."
# Backup and restore the GPT partition table
#sudo sgdisk -e $img # sudo sgdisk --backup=gpt.bak --load-backup=gpt.bak $img
#sudo kpartx -a $img