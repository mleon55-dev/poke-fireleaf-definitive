@ Test-only call trampoline, loaded into unused EWRAM by safari_test.lua.
@ The script points gMain.callback1 here; the stub restores the previous
@ callback, calls one game function, and records the result.
@ Mailbox: +0 function, +4..+16 r0-r3, +20..+32 stack args,
@          +36 previous callback1, +40 result, +44 done flag.
@ Assemble with --defsym GMAIN=<address of gMain>.
        .syntax unified
        .thumb
        .equ MAILBOX, 0x0203FC00

        push {r4, r5, lr}
        ldr r4, =MAILBOX
        ldr r0, [r4, #36]
        ldr r1, =GMAIN
        str r0, [r1]
        sub sp, #16
        ldr r0, [r4, #20]
        str r0, [sp, #0]
        ldr r0, [r4, #24]
        str r0, [sp, #4]
        ldr r0, [r4, #28]
        str r0, [sp, #8]
        ldr r0, [r4, #32]
        str r0, [sp, #12]
        ldr r5, [r4, #0]
        ldr r0, [r4, #4]
        ldr r1, [r4, #8]
        ldr r2, [r4, #12]
        ldr r3, [r4, #16]
        bl call_r5
        add sp, #16
        str r0, [r4, #40]
        movs r0, #1
        str r0, [r4, #44]
        pop {r4, r5}
        pop {r0}
        bx r0
call_r5:
        bx r5
        .align 2
        .pool
