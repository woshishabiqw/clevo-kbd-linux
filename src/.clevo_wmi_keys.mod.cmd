savedcmd_clevo_wmi_keys.mod := printf '%s\n'   clevo_wmi_keys.o | awk '!x[$$0]++ { print("./"$$0) }' > clevo_wmi_keys.mod
