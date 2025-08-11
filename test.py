import sys
import os

# Ajoute le dossier parent au PYTHONPATH pour trouver le package FATtools
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "FATtools")))

import FATtools
from FATtools import exFAT

print("FATtools importé avec succès.")

# Chemin du fichier temporaire pour le boot sector
boot_sector_path = "test_boot_sector.bin"

# Paramètres de test (exemple)
sector_size = 512
sectors_per_cluster = 8
total_sectors = 65536
fat_offset = 128
fat_length = 256
cluster_heap_offset = 384
cluster_count = 8192
volume_serial = 0x12345678

# Création d'un fichier temporaire pour écrire le boot sector
with open(boot_sector_path, "wb+") as fp:
    exFAT.write_exfat_boot_sector(
        fp,
        sector_size,
        sectors_per_cluster,
        total_sectors,
        fat_offset,
        fat_length,
        cluster_heap_offset,
        cluster_count,
        volume_serial
    )
    fp.seek(0)
    boot_data = fp.read(sector_size)
    print("Boot sector écrit, signature :", boot_data[3:11], "fin :", boot_data[510:512])

# Nettoyage du fichier
