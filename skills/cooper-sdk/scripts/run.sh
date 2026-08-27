#!/bin/sh
# cooper-sdk - Dynamic SDK info CLI (POSIX compatible)
set -e

get_libraries() {
    find /usr/lib64 -maxdepth 1 -type f \( -name '*.so' -o -name '*.so.*' \) 2>/dev/null | awk '
    {
        n = split($0, parts, "/")
        file = parts[n]
        ver = ""
        disp_name = ""

        if (file ~ /-[0-9]+(\.[0-9]+)*\.so$/) {
            ver = file
            sub(/.*-/, "", ver)
            sub(/\.so$/, "", ver)
            disp_name = file
        }
        else if (file ~ /\.so\.[0-9]/) {
            disp_name = file
            sub(/\.so\.[0-9].*$/, ".so", disp_name)
            ver = file
            sub(/.*\.so\./, "", ver)
        }
        else if (file ~ /\.so\.[^.]+$/) {
            disp_name = file
            sub(/\.[^.]*$/, "", disp_name)
            ver = file
            sub(/.*\.so\./, "", ver)
        }
        else if (file ~ /\.so$/) {
            disp_name = file
            ver = "unknown"
        }
        else {
            next
        }

        printf "\t\t{\"name\"=\"%s\", \"version\"=\"%s\"},\n", disp_name, ver
    }' | sed '$s/,$//'
}

get_tools() {
    for path in /usr/bin/*; do
        [ -e "$path" ] || continue
        [ -x "$path" ] || continue
        [ -d "$path" ] && continue
        line=$(basename "$path")
        case "$line" in
            test_*) continue ;;
            '['|'[[') continue ;;
        esac
        printf '\t\t{"name"="%s"},\n' "$line"
    done | sed '$s/,$//'
}

get_demos() {
    for path in /usr/bin/*; do
        [ -e "$path" ] || continue
        [ -x "$path" ] || continue
        [ -d "$path" ] && continue
        line=$(basename "$path")
        case "$line" in
            test_*) printf '\t\t{"name"="%s"},\n' "$line" ;;
        esac
    done | sed '$s/,$//'
}

output_all() {
    printf '{\n\tlibraries: [\n'
    get_libraries
    printf '\t],\n\ttools: [\n'
    get_tools
    printf '\t],\n\tdemos: [\n'
    get_demos
    printf '\t]\n}\n'
}

output_section() {
    case "$1" in
        library) printf '{\n\tlibraries: [\n'; get_libraries; printf '\t]\n}\n' ;;
        tool)    printf '{\n\ttools: [\n';    get_tools;    printf '\t]\n}\n' ;;
        demo)    printf '{\n\tdemos: [\n';    get_demos;    printf '\t]\n}\n' ;;
        *) echo "Error: unknown section '$1'" >&2; exit 1 ;;
    esac
}

check_has() {
    name="$1"
    path="/usr/bin/$name"

    if [ -x "$path" ]; then
        printf 'found: %s\n' "$path"
        return 0
    fi
    if [ -e "$path" ]; then
        echo "not executable: $path" >&2
        return 1
    fi
    echo "missing: $path" >&2
    return 1
}

usage() {
    cat <<HELP
Usage: $0 [--get <library|tool|demo|sdk>] [--has <name>] [-o <file>]
  --get <key>   Output section: library, tool, demo, or sdk (all three).
                Omit --get for the same result as --get sdk.
  --has <name>  Exit 0 if /usr/bin/<name> exists and is executable (dependency gate).
  -o <file>     Write output to <file> instead of stdout.
  -h, --help    Show this help.
HELP
}

KEY=""
OUTPUT_FILE=""
HAS_NAME=""
while [ $# -gt 0 ]; do
    case "$1" in
        --get) KEY="$2"; shift 2 ;;
        --has) HAS_NAME="$2"; shift 2 ;;
        -o)    OUTPUT_FILE="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
    esac
done

if [ -n "$HAS_NAME" ]; then
    check_has "$HAS_NAME"
    exit $?
fi

[ -n "$OUTPUT_FILE" ] && exec > "$OUTPUT_FILE"

if [ -n "$KEY" ]; then
    if [ "$KEY" = "sdk" ]; then
        output_all
    else
        output_section "$KEY"
    fi
else
    output_all
fi