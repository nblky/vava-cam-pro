.syntax unified
.arm
.section .entry,"ax",%progbits
.global start_worker
start_worker:
  ldr pc, [pc, #-4]
  .word portal
.section .web,"a",%progbits
.global page,page_end
page:
  .incbin "/out/page.gz"
page_end:
.section .note.GNU-stack,"",%progbits
