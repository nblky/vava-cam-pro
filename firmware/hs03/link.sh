set -euo pipefail
cc=${1}gcc
flags=(-Os -mcpu=cortex-a7 -mthumb -mfloat-abi=soft -fno-pic -fno-pie -ffreestanding -ffunction-sections -fdata-sections -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-stack-protector -fstack-usage -Wall -Wextra -Werror)
"$cc" "${flags[@]}" -c /src/entry.S /src/portal.c /src/form.c
"${1}ld" -T /src/liteos.ld --gc-sections -Map /out/liteos.map -o /out/liteos.elf entry.o portal.o form.o
"${1}nm" -n /out/liteos.elf > /out/liteos.nm
"${1}objdump" -d /out/liteos.elf > /out/liteos.asm
for section in pair extension web; do
    "${1}objcopy" -O binary -j ".$section" /out/liteos.elf "/out/$section.bin"
done
cat ./*.su > /out/stack.txt
