# WebAssembly front end. Configure with the Emscripten toolchain:
#
#   emcmake cmake -S . -B build-web -DNRT_WEB=ON [-DNRT_GAMES="nrt_demo;mappy"]
#   cmake --build build-web
#
# Output: build-web/platform/web/www/{index.html, nrt-web.js, audio-worklet.js, nrt_web.js, nrt_web.wasm}.
# Games listed in NRT_GAMES need generated/<slug>/ and generated/registry_<slug>.c (tools/gen_insn.py, tools/gen_registry.py);
# several slugs share one registry, so a combined registry generated/registry_web.c is used when more than one is given.
set(sources web_main.cpp)
set(defs "")
if(NRT_GAMES)
  set(registry ${CMAKE_SOURCE_DIR}/generated/registry_web.c)
  if(NOT EXISTS ${registry})
    message(FATAL_ERROR "generated/registry_web.c is missing: python tools/gen_registry.py --file registry_web.c ${NRT_GAMES}")
  endif()
  set(game_sources ${registry})
  foreach(game ${NRT_GAMES})
    list(APPEND game_sources ${CMAKE_SOURCE_DIR}/generated/${game}/nrt_game_code.c ${CMAKE_SOURCE_DIR}/generated/${game}/nrt_game_data.c)
  endforeach()
  set_source_files_properties(${game_sources} PROPERTIES LANGUAGE C COMPILE_OPTIONS "-Wno-unused-variable;-Wno-unused-but-set-variable;-Wno-error")
  list(APPEND sources ${game_sources})
  list(APPEND defs NRT_EMBEDDED_GAME)
endif()

add_executable(nrt_web ${sources})
target_include_directories(nrt_web PRIVATE ${CMAKE_SOURCE_DIR}/platform/common)
target_link_libraries(nrt_web PRIVATE nrt)
target_compile_definitions(nrt_web PRIVATE ${defs})
set_target_properties(nrt_web PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}/www
  SUFFIX ".js")
target_link_options(nrt_web PRIVATE
  -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createNrt -sENVIRONMENT=web -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=33554432
  -sEXPORTED_FUNCTIONS=_malloc,_free -sEXPORTED_RUNTIME_METHODS=ccall,cwrap,HEAPU8,UTF8ToString -sFILESYSTEM=0 -O2)

# The page and its scripts, copied next to the module.
foreach(f index.html nrt-web.js audio-worklet.js)
  configure_file(${CMAKE_CURRENT_SOURCE_DIR}/www/${f} ${CMAKE_CURRENT_BINARY_DIR}/www/${f} COPYONLY)
endforeach()
configure_file(${CMAKE_CURRENT_SOURCE_DIR}/demo/nrt_demo.nes ${CMAKE_CURRENT_BINARY_DIR}/www/nrt_demo.nes COPYONLY)
