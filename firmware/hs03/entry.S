.syntax unified
.arm
.section .entry,"ax",%progbits
.global start_worker
start_worker:
  ldr pc, [pc, #-4]
  .word portal
.section .web,"a",%progbits
.global page,page_end,ap_key
page:
  .incbin "/out/page.gz"
page_end:
ap_key:
  .incbin "/out/ap.key"
  .byte 0
.section .note.GNU-stack,"",%progbits
