#!/bin/sh
# usage: run_renode.sh path/to/nrt_stm32.elf [seconds of emulated time] [renode dir]
# Runs the firmware on Renode's STM32H743 model and prints the USART3 console (the frame digests).
ELF=$1; SECS=${2:-60}; R=${3:-$HOME/renode}
LOG=/tmp/nrt_stm32_uart.log
rm -f $LOG
cat > /tmp/nrt_stm32.resc <<EOS
mach create "stm32h743"
machine LoadPlatformDescription @$R/platforms/cpus/stm32h743.repl
sysbus LoadELF @$ELF
usart3 CreateFileBackend @$LOG true
emulation RunFor "00:00:$SECS"
quit
EOS
"$R/renode" --disable-xwt --console -e "include @/tmp/nrt_stm32.resc" > /tmp/nrt_stm32_renode.log 2>&1
cat $LOG
