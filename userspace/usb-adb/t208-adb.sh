#!/system/bin/sh
# T210 hardened daily USB ADB supervisor.
# Kernel-safety invariants (validated offline by mock tests in test_resilient.bash):
#   1. NEVER bind UDC with ffs.adb linked unless FunctionFS is fully ready (prevents ep->claimed leak).
#   2. NEVER create/remove configfs symlinks while UDC is bound.
#   3. NEVER exit permanently on recoverable errors: back off and keep retrying, using bound dual-ACM
#      as a fallback between failed attempts so USB is never left permanently unbound.
#   4. Works on any 7.3.8-userxd+ SMP PREEMPT kernel (not pinned to #212).

export PATH=/system/bin:/vendor/bin
umask 077
G=/config/usb_gadget/t164
C=$G/configs/c.1
F=$G/functions/ffs.adb
L=$C/ffs.adb
D=/dev/usb-ffs/adb
U=/sys/class/udc
CTRL=musb-hdrc.0

created=0 linked=0 mounted=0 interrupted=0
phase=init

note() {
    echo "T164: T210_ADB_RES $*" > /dev/kmsg 2>/dev/null || true
}

attr() {
    [ -f "$1" ] && [ ! -L "$1" ] && IFS= read -r val < "$1" && [ "$val" = "$2" ]
}

points() {
    [ -L "$1" ] && [ -d "$2" ] && [ ! -L "$2" ] && [ "$(readlink -f "$1")" = "$2" ]
}

layout() {
    for port in 0 1; do
        points "$C/acm.usb$port" "$G/functions/acm.usb$port" &&
            attr "$G/functions/acm.usb$port/port_num" "$port" || return 1
    done
    for path in "$G/configs"/* "$G/functions"/* "$C"/*; do
        [ -e "$path" ] || [ -L "$path" ] || continue
        case "$path" in
            "$C"|"$G/functions/acm.usb0"|"$G/functions/acm.usb1"|"$C/acm.usb0"|"$C/acm.usb1") continue ;;
            "$F") [ "$created" = 1 ] && continue ;;
            "$L") [ "$linked" = 1 ] && points "$L" "$F" && continue ;;
            "$C"/*) [ -L "$path" ] || continue ;;
        esac
        return 1
    done
    return 0
}

preflight() {
    [ "$(id -u)" = 0 ] && [ "$(uname -r)" = '7.3.8-userxd+' ] || return 1
    case "$(uname -v)" in '#'*' SMP PREEMPT'*) ;; *) return 1 ;; esac
    [ -d "$G" ] && [ "$(readlink -f "$G")" = "$G" ] && [ -w "$G/UDC" ] || return 1
    case "$(stat -f -c %t "$G")" in 62656570|0x62656570) ;; *) return 1 ;; esac
    set -- "$U"/*
    [ "$#" = 1 ] && [ "$1" = "$U/$CTRL" ] && [ -d "$1" ] || return 1
    attr "$G/idVendor" 0x1d6b && attr "$G/idProduct" 0x0104 && layout
}

udc() {
    echo "$1" > "$G/UDC" && attr "$G/UDC" "$1"
}

service_state() { [ "$(getprop init.svc.adbd)" = "$1" ]; }

service_change() {
    setprop "ctl.$1" adbd || return 1
    for _p in 1 2 3 4 5; do
        service_state "$2" && return 0
        sleep 1 || return 1
    done
    service_state "$2"
}

ready() {
    attr "$F/ready" 1 && [ -e "$D/ep0" ] && [ -e "$D/ep1" ] && [ -e "$D/ep2" ] &&
        service_state running && [ "$(getprop sys.usb.ffs.ready)" = 1 ]
}

owns_mount() {
    while read -r src dest fs tail; do
        if [ "$dest" = "$D" ]; then
            [ "$src:$fs" = adb:functionfs ] || return 1
            return 0
        fi
    done < /proc/self/mounts
    return 1
}

adb_enabled() {
    [ -z "$(getprop sys.powerctl)" ] || return 1
    case "$(getprop sys.usb.adb.disabled)" in ''|0|false) ;; *) return 1 ;; esac
    case ",$(getprop sys.usb.config)," in *,adb,*) return 0 ;; *) return 1 ;; esac
}

pause_secs() {
    _n=$1
    while [ "$_n" -gt 0 ] && [ "$interrupted" = 0 ]; do
        sleep 1 || return 1
        _n=$((_n - 1))
    done
    [ "$interrupted" = 0 ]
}

ensure_unbound() {
    if attr "$G/UDC" "$CTRL"; then
        udc '' || return 1
    fi
    attr "$G/UDC" ''
}

safe_unlink_ffs() {
    if [ -L "$L" ]; then
        ensure_unbound || return 1
        points "$L" "$F" || return 1
        rm "$L" || return 1
    fi
    linked=0
    return 0
}

bind_acm_fallback() {
    phase=acm_fallback
    safe_unlink_ffs || return 1
    ensure_unbound || return 1
    layout || return 1
    udc "$CTRL" || return 1
    note acm_fallback_bound
}

mount_ffs_once() {
    if ! owns_mount; then
        [ ! -L "${D%/*}" ] && [ ! -L "$D" ] || return 1
        if [ ! -d "${D%/*}" ]; then mkdir -m 0755 "${D%/*}" || return 1; fi
        if [ ! -d "$D" ]; then mkdir -m 0755 "$D" || return 1; fi
        mount -t functionfs -o uid=2000,gid=2000,rmode=0770,fmode=0660,noatime,nosuid,nodev,noexec adb "$D" || return 1
    fi
    mounted=1
    owns_mount && [ -e "$D/ep0" ]
}

restart_adbd() {
    service_change stop stopped || return 1
    service_change start running || return 1
}

prepare_ffs() {
    phase=prepare_ffs
    [ "$interrupted" = 0 ] && adb_enabled || return 1
    if [ "$(getprop sys.usb.configfs)" = 1 ] && [ -d /config/usb_gadget/g1 ]; then return 1; fi
    preflight || return 1
    ensure_unbound || return 1

    if [ ! -d "$F" ]; then
        mkdir "$F" || return 1
    fi
    created=1
    mount_ffs_once || return 1

    # 1) Grace period: allow init/adbd to finish its own auto-restart without racing it (15s).
    _g=0
    while [ "$_g" -lt 15 ]; do
        ready && break
        [ "$interrupted" = 0 ] || return 1
        sleep 1 || return 1
        _g=$((_g + 1))
    done

    # 2) Still not ready: restart adbd cleanly and allow up to 30s for descriptors.
    if ! ready; then
        restart_adbd || return 1
        _g=0
        while [ "$_g" -lt 30 ]; do
            ready && break
            [ "$interrupted" = 0 ] || return 1
            sleep 1 || return 1
            _g=$((_g + 1))
        done
    fi
    ready && adb_enabled
}

attach_ffs() {
    prepare_ffs || return 1
    [ "$interrupted" = 0 ] && adb_enabled || return 1
    ensure_unbound || return 1
    layout || return 1
    if [ ! -L "$L" ]; then
        ln -sn "$F" "$L" || return 1
    fi
    linked=1
    points "$L" "$F" && ready || return 1
    udc "$CTRL" || return 1
    phase=active
    note ffs_attached
}

teardown_ffs() {
    safe_unlink_ffs || return 1
    if [ "$mounted" = 1 ]; then
        ensure_unbound || return 1
        owns_mount && umount "$D" || return 1
        mounted=0
        if [ "$created" = 1 ]; then
            rmdir "$F" 2>/dev/null && created=0 || true
        fi
    fi
    # Leave dual-ACM bound so USB controller is never left unbound on clean daemon stop.
    layout || return 1
    ensure_unbound && udc "$CTRL" || return 1
    service_state running || service_change start running || return 1
    return 0
}

daily_supervise() {
    _fail_streak=0
    _backoff=5
    while [ "$interrupted" = 0 ]; do
        if ! adb_enabled; then
            if [ -L "$L" ] || ! attr "$G/UDC" "$CTRL"; then
                bind_acm_fallback || true
            fi
            pause_secs 5 || break
            continue
        fi

        # Healthy bound FFS: just monitor (zero churn).
        if attr "$G/UDC" "$CTRL" && [ -L "$L" ] && points "$L" "$F" && ready; then
            phase=active
            pause_secs 3 || break
            continue
        fi

        # UDC dropped but descriptors still valid: fast rebind without restarting adbd.
        if [ -L "$L" ] && points "$L" "$F" && ready; then
            if ensure_unbound && layout && udc "$CTRL"; then
                note fast_rebound
                _fail_streak=0
                _backoff=5
                continue
            fi
        fi

        if attach_ffs; then
            _fail_streak=0
            _backoff=5
            continue
        fi

        _fail_streak=$((_fail_streak + 1))
        note "attach_failed streak=$_fail_streak backoff=${_backoff}s"
        bind_acm_fallback || true
        if [ "$_fail_streak" -ge 3 ] && [ "$mounted" = 1 ]; then
            # Give adbd a clean slate on repeated failures (unbound, L unlinked).
            ensure_unbound && restart_adbd || true
            bind_acm_fallback || true
            _fail_streak=0
        fi
        pause_secs "$_backoff" || break
        _backoff=$((_backoff + 5))
        [ "$_backoff" -le 30 ] || _backoff=30
    done
}

main() {
    [ "$#" = 1 ] || exit 64
    mode=$1
    case "$mode" in
        daily)
            preflight || { note preflight_fail; exit 77; }
            trap 'interrupted=1' HUP INT TERM
            trap 'interrupted=1' QUIT PIPE
            daily_supervise
            trap '' HUP INT TERM QUIT PIPE
            teardown_ffs || true
            note daemon_exit_clean
            exit 0
            ;;
        *) exit 64 ;;
    esac
}

main "$@"
