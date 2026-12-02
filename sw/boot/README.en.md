# Board boot device tree

**English** · [Русский](README.md)

The board loads its DT from `devicetree.dtb` on the FAT partition
`/dev/mmcblk0p1` (next to `BOOT.bin`, `uImage` and the u-boot environment).

| File | What |
|---|---|
| `devicetree.dtb.orig` | the original (md5 `3d49a903132423bfd5fb1bae894365d7`), kept on the partition under the same name |
| `devicetree_awg.dtb` | the original + the AWG buffer (md5 `659059ac343d8d6176deaa8f277514f3`) |

The only difference is a node in `reserved-memory`:

    awg_buf@20000000 {
        reg = <0x20000000 0x20000000>;   /* 512 MB for Arb/IQ, read by the PL over HP0 */
        no-map;
    };

Linux keeps 512 MB (0x0…0x1FFF_FFFF), minus the board's other reservations.
The buffer is accessed through `/dev/mem` (mmap with `O_SYNC` — uncached,
~420 MB/s writes, the PL sees the data without cache flushes).

Install (on the board):

    sudo mount /dev/mmcblk0p1 /mnt/p1
    sudo cp devicetree_awg.dtb /mnt/p1/devicetree.dtb && sync
    sudo umount /mnt/p1 && sudo reboot

Rollback if the board does not boot: put the SD card into a computer and copy
`devicetree.dtb.orig` over `devicetree.dtb` on the FAT partition.
