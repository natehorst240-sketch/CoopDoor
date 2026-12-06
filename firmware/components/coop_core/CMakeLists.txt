# Hardware-independent logic; also compiled on the host by test/host.
idf_component_register(
    SRCS "coop_config.c" "door_fsm.c" "energy_policy.c" "motion_profile.c" "tmc2209_proto.c"
    INCLUDE_DIRS "include")
target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra -Werror)
