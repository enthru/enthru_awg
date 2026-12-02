# Загрузочный device tree платы

[English](README.en.md) · **Русский**

Плата грузит DT из `devicetree.dtb` на FAT-разделе `/dev/mmcblk0p1`
(рядом `BOOT.bin`, `uImage` и окружение u-boot).

| Файл | Что |
|---|---|
| `devicetree.dtb.orig` | оригинал (md5 `3d49a903132423bfd5fb1bae894365d7`), на разделе лежит рядом с тем же именем |
| `devicetree_awg.dtb` | оригинал + буфер AWG (md5 `659059ac343d8d6176deaa8f277514f3`) |

Единственное отличие — узел в `reserved-memory`:

    awg_buf@20000000 {
        reg = <0x20000000 0x20000000>;   /* 512 МБ под Arb/IQ, читает PL через HP0 */
        no-map;
    };

Linux остаётся 512 МБ (0x0…0x1FFF_FFFF). Буфер доступен через `/dev/mem`
(mmap с `O_SYNC` — некэшируемо, запись ~420 МБ/с, PL видит данные без сброса кэша).

Установка (на плате):

    sudo mount /dev/mmcblk0p1 /mnt/p1
    sudo cp devicetree_awg.dtb /mnt/p1/devicetree.dtb && sync
    sudo umount /mnt/p1 && sudo reboot

Откат, если плата не грузится: SD-карту в компьютер, на FAT-разделе
скопировать `devicetree.dtb.orig` поверх `devicetree.dtb`.
