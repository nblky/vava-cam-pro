/* Only HS03 1.4.0.54. Absolute ARM function symbols are called by BLX. */
ENTRY(portal)
SECTIONS {
  .pair 0x40020990 : { KEEP(*(.entry)) *(.pairtext) }
  .extension 0x404e7480 : { KEEP(*(.endpoint)) *(.text .text.*) }
  .web 0x40699040 : { *(.rodata .rodata.*) KEEP(*(.web)) }
  .unexpected : { *(.bss* .data* COMMON .got* .init* .fini*) }
  /DISCARD/ : { *(.ARM.exidx* .ARM.extab* .comment .note*) }
  ASSERT(SIZEOF(.pair) <= 0x254, "old worker overflow")
  ASSERT(SIZEOF(.extension) <= 0xb80, "code overflow")
  ASSERT(SIZEOF(.web) <= 0xfc0, "page overflow")
  ASSERT(SIZEOF(.unexpected) == 0, "unexpected writable image")
}
memcpy = 0x40414260;
memset = 0x404145a4;
strcmp = 0x404146e0;
netif_find = 0x40476108;
dhcp_stop = 0x40460684;
netif_up = 0x40460544;
notify_ip = 0x4039824c;
wpa_stop = 0x4030ab38;
wpa_start = 0x4030aa1c;
init_completion = 0x4041c2d4;
wait_completion = 0x4041c40c;
ms_to_ticks = 0x403eba6c;
set_wifi_pm = 0x40396ccc;
start_ap = 0x4002ba80;
stop_ap = 0x40316f34;
join_home = 0x4002aefc;
sleep_ms = 0x40419010;
open_tcp = 0x40468b60;
set_opt = 0x4046967c;
bind_ip = 0x40467630;
listen_ip = 0x40467a08;
accept_ip = 0x40467288;
connect_ip = 0x404678c0;
recv_ip = 0x404681a8;
send_ip = 0x40468450;
close_ip = 0x404677dc;
parse_ip = 0x4046a92c;
serial_number = 0x4001e4b8;
nonce_word = 0x40402138;
guest_field = 0x40029db0;
encode_frame = 0x4001dfec;
crc = 0x4001d590;
pair_write = 0x4001ac0c;
pair_read = 0x4001ab34;
report_pair = 0x4002e510;
restart_host = 0x4002e75c;
allocate = 0x40401f84;
release = 0x40401f50;
