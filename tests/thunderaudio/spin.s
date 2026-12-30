@ Test-only delay, loaded into unused EWRAM by thunderaudio_test.lua.
@ The script redirects the main thread here from inside m4aMPlayImmInit. The
@ stub waits until one VBlank interrupt (and its sound update) has run, then
@ resumes where it left off with r0-r2 intact. It stands in for a frame that
@ runs long at that instruction; no game data is written.
@ Mailbox: +0 resume address (Thumb bit set), +4 address of gMain.vblankCounter2.
        .syntax unified
        .thumb
        .equ MAILBOX, 0x0203FBF0

        sub sp, #4
        push {r0, r1, r2}
        ldr r0, =MAILBOX
        ldr r1, [r0, #0]
        str r1, [sp, #12]
        ldr r0, [r0, #4]
        ldr r1, [r0]
1:      ldr r2, [r0]
        cmp r2, r1
        beq 1b
        pop {r0, r1, r2}
        pop {pc}
        .align 2
        .pool
