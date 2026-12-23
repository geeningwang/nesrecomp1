# Toolchain file for the STM32 firmware: cmake -S . -B build-stm32 -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake -DNRT_STM32=ON
set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR arm)
set(CMAKE_C_COMPILER arm-none-eabi-gcc)
set(CMAKE_CXX_COMPILER arm-none-eabi-g++)
set(CMAKE_ASM_COMPILER arm-none-eabi-gcc)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)
# -fsigned-char: the interpreter's branch offset is `(char)temp` and the generated functions copy it; plain char is unsigned on ARM.
set(NRT_MCU_FLAGS -mcpu=cortex-m7 -mthumb -mfloat-abi=soft -fsigned-char)
string(REPLACE ";" " " NRT_MCU_FLAGS_STR "${NRT_MCU_FLAGS}")
set(CMAKE_C_FLAGS_INIT "${NRT_MCU_FLAGS_STR} -ffunction-sections -fdata-sections")
set(CMAKE_CXX_FLAGS_INIT "${NRT_MCU_FLAGS_STR} -ffunction-sections -fdata-sections -fno-exceptions -fno-rtti -fno-threadsafe-statics -fno-use-cxa-atexit")
set(CMAKE_EXE_LINKER_FLAGS_INIT "${NRT_MCU_FLAGS_STR} -nostartfiles --specs=nano.specs --specs=nosys.specs -Wl,--gc-sections")
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
