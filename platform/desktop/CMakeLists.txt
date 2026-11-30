# Desktop front end (SDL2): game_<slug> executables with generated code linked in, and nrt_play for any .nes file.
#
#   cmake -S . -B build -DNRT_DESKTOP=ON -DSDL2_DIR=<dir with sdl2-config.cmake> -DNRT_GAMES="mappy"
#
# For each slug in NRT_GAMES: python tools/gen_insn.py --game "<Name>" and
# python tools/gen_registry.py --file registry_<slug>.c <slug> must have been run (generated/ is never committed).
find_package(SDL2 CONFIG REQUIRED)

function(nrt_desktop_target name)
  target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/platform/common)
  target_link_libraries(${name} PRIVATE nrt)
  if(TARGET SDL2::SDL2main)
    target_link_libraries(${name} PRIVATE SDL2::SDL2main)
  endif()
  if(TARGET SDL2::SDL2)
    target_link_libraries(${name} PRIVATE SDL2::SDL2)
  else()
    target_link_libraries(${name} PRIVATE SDL2::SDL2-static)
  endif()
  target_compile_definitions(${name} PRIVATE _CRT_SECURE_NO_WARNINGS)
  if(MSVC)
    target_compile_options(${name} PRIVATE /W4 /WX /wd4127 /wd4100)
  else()
    target_compile_options(${name} PRIVATE -Wall -Wextra -Werror -Wno-unused-parameter)
  endif()
endfunction()

add_executable(nrt_play main.cpp)
nrt_desktop_target(nrt_play)

if(MSVC)
  # SDL2.dll next to every executable.
  get_target_property(sdl_dll SDL2::SDL2 IMPORTED_LOCATION)
endif()

foreach(game ${NRT_GAMES})
  set(registry ${CMAKE_SOURCE_DIR}/generated/registry_${game}.c)
  if(EXISTS ${registry} AND EXISTS ${CMAKE_SOURCE_DIR}/generated/${game}/nrt_game_code.c)
    set(sources ${CMAKE_SOURCE_DIR}/generated/${game}/nrt_game_code.c ${CMAKE_SOURCE_DIR}/generated/${game}/nrt_game_data.c ${registry})
    set_source_files_properties(${sources} PROPERTIES LANGUAGE C)
    add_executable(game_${game} main.cpp ${sources})
    nrt_desktop_target(game_${game})
    target_compile_definitions(game_${game} PRIVATE NRT_EMBEDDED_GAME)
    # The generated C is machine written; keep the warning set the harness uses for it.
    if(MSVC)
      set_source_files_properties(${sources} PROPERTIES COMPILE_OPTIONS "/W3;/wd4244;/wd4267;/wd4127;/wd4101;/wd4189;/WX-")
    else()
      set_source_files_properties(${sources} PROPERTIES COMPILE_OPTIONS "-Wno-unused-variable;-Wno-unused-but-set-variable;-Wno-error")
    endif()
  else()
    message(WARNING "game ${game}: generated/${game} or generated/registry_${game}.c is missing (tools/gen_insn.py, tools/gen_registry.py --file registry_${game}.c ${game})")
  endif()
endforeach()
