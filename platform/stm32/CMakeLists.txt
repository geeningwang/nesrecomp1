# STM32H743 bring-up firmware (cross build): the runtime, the recompiled public demo game and a USART3 console.
#   python tools/gen_insn.py --rom platform/web/demo/nrt_demo.nes --name nrt_demo
#   cmake -S . -B build-stm32 -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake -DNRT_STM32=ON -DCMAKE_BUILD_TYPE=MinSizeRel
#   cmake --build build-stm32      -> build-stm32/platform/stm32/nrt_stm32.elf
set(demo_gen ${CMAKE_SOURCE_DIR}/generated/nrt_demo)
if(NOT EXISTS ${demo_gen}/nrt_game_code.c)
  message(FATAL_ERROR "generated/nrt_demo is missing: python tools/gen_insn.py --rom platform/web/demo/nrt_demo.nes --name nrt_demo")
endif()
set(input_inc ${CMAKE_CURRENT_BINARY_DIR}/demo_input.inc)
add_custom_command(OUTPUT ${input_inc}
  COMMAND ${CMAKE_COMMAND} -E env python3 ${CMAKE_SOURCE_DIR}/tools/make_stm32_input.py ${CMAKE_SOURCE_DIR}/platform/web/demo/nrt_demo.in ${input_inc} --frames 600
  DEPENDS ${CMAKE_SOURCE_DIR}/platform/web/demo/nrt_demo.in ${CMAKE_SOURCE_DIR}/tools/make_stm32_input.py)
set(game_sources ${demo_gen}/nrt_game_code.c ${demo_gen}/nrt_game_data.c)
set_source_files_properties(${game_sources} PROPERTIES LANGUAGE C COMPILE_OPTIONS "-Wno-unused-variable;-Wno-unused-but-set-variable")
add_executable(nrt_stm32 startup.c main.cpp ${game_sources} ${input_inc})
target_include_directories(nrt_stm32 PRIVATE ${CMAKE_SOURCE_DIR}/platform/hal ${CMAKE_CURRENT_BINARY_DIR})
target_link_libraries(nrt_stm32 PRIVATE nrt)
option(NRT_STM32_DEBUG "print the CPU state with every frame digest" OFF)
target_compile_definitions(nrt_stm32 PRIVATE NRT_EMBEDDED_GAME $<$<BOOL:${NRT_STM32_DEBUG}>:NRT_STM32_DEBUG>)
target_link_options(nrt_stm32 PRIVATE -T${CMAKE_CURRENT_SOURCE_DIR}/stm32h743.ld -Wl,-Map=${CMAKE_CURRENT_BINARY_DIR}/nrt_stm32.map)
add_custom_command(TARGET nrt_stm32 POST_BUILD COMMAND arm-none-eabi-size $<TARGET_FILE:nrt_stm32>)
