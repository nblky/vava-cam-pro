.syntax unified
.arm
.section .entry,"ax",%progbits
.global start_worker
start_worker:
  ldr pc, [pc, #-4]
  .word portal

/* Original RF setup saved LR and already stored the DTIM value. Only a
 * cold pairing boot gets a different power profile. r2 stays 1 for the
 * remaining RF fields. Do not touch fast resume or TX calibration. */
.global pairing_rf
pairing_rf:
  str r2, [r3, #0x34]
  ldr ip, =0x407d2eb0
  ldr r0, [ip, #-0x17c]
  cmp r0, #0
  bxne lr
  ldrb r0, [ip]
  cmp r0, #0
  ldreq r0, [ip, #-24]
  cmp r0, #0
  movne r0, #0
  strne r0, [r3, #0x34]
  strne r2, [r3, #0x30]
  bx lr

/* The fast-wake branch precedes this site. At normal boot the radio and
 * completion are initialized, and r4 == 0. Keep the original startup tail
 * (including the MCU mode check) with or without the supplicant. */
.global before_sta, pair_request, disconnect_if_active
before_sta:
  ldr r0, =0x407d2eb0
  movw r1, #0xd624           /* original instruction at 0x4002ac28 */
  ldrb r3, [r0]
  cmp r3, #0
  ldreq r3, [r0, #-24]       /* pending MCU 0x13 */
  cmp r3, #0
  bxeq lr
  ldr pc, =0x4002ac90

/* 0x12 sets a byte in the boot reply. A 0x13 arriving before net-ready
 * instead sets a word, cleared by the original pairing dispatcher. */
pair_request:
  ldrb r3, [r0]
  cmp r3, #0
  ldreq r3, [r0, #-24]
  bx lr

disconnect_if_active:
  ldr r3, =0x40812748
  ldr r3, [r3]
  cmp r3, #0
  bxeq lr
  ldr pc, =0x4002afb8
  .ltorg

.section .web,"a",%progbits
.global page,page_end
page:
  .incbin "/out/page.gz"
page_end:
.section .note.GNU-stack,"",%progbits
