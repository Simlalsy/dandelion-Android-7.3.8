/* gps_bridge: single-connection TCP server on 127.0.0.1:39420 <-> /dev/stpgps.
 * Avoids Windows adb shell stdin 0x1A EOF truncation. Used with `adb forward`.
 * Opens /dev/stpgps only AFTER a client connects (WMT GPS on), closes on disconnect
 * (WMT GPS off). Max 900s session lifetime. No file writes, no mmap.
 */
#define SYS_read 63
#define SYS_write 64
#define SYS_close 57
#define SYS_openat 56
#define SYS_ioctl 29
#define SYS_exit 93
#define SYS_ppoll 73
#define SYS_clock_gettime 113
#define SYS_nanosleep 101
#define SYS_socket 198
#define SYS_bind 200
#define SYS_listen 201
#define SYS_accept 202
#define SYS_setsockopt 208

static long sc3(long n, long a, long b, long c) {
    register long x0 __asm__("x0") = a;
    register long x1 __asm__("x1") = b;
    register long x2 __asm__("x2") = c;
    register long x8 __asm__("x8") = n;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}
static long sc4(long n, long a, long b, long c, long d) {
    register long x0 __asm__("x0") = a;
    register long x1 __asm__("x1") = b;
    register long x2 __asm__("x2") = c;
    register long x3 __asm__("x3") = d;
    register long x8 __asm__("x8") = n;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3), "r"(x8) : "memory");
    return x0;
}
static long sc5(long n, long a, long b, long c, long d, long e) {
    register long x0 __asm__("x0") = a;
    register long x1 __asm__("x1") = b;
    register long x2 __asm__("x2") = c;
    register long x3 __asm__("x3") = d;
    register long x4 __asm__("x4") = e;
    register long x8 __asm__("x8") = n;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x8) : "memory");
    return x0;
}

struct pollfd { int fd; short events; short revents; };
struct sockaddr_in {
    unsigned short sin_family;
    unsigned short sin_port;      /* network byte order */
    unsigned int sin_addr;        /* network byte order */
    unsigned char zero[8];
};

static unsigned long now_ms(void) {
    long ts[2] = {0, 0};
    sc3(SYS_clock_gettime, 1, (long)ts, 0);
    return (unsigned long)ts[0] * 1000UL + (unsigned long)ts[1] / 1000000UL;
}
static void sleep_ms(int ms) {
    long ts[2];
    ts[0] = ms / 1000; ts[1] = (long)(ms % 1000) * 1000000L;
    sc3(SYS_nanosleep, (long)ts, 0, 0);
}

static int write_all_n(int fd, const unsigned char *p, long n, int retry_enospc) {
    long off = 0, tries = 0;
    while (off < n) {
        long w = sc3(SYS_write, fd, (long)(p + off), n - off);
        if (w > 0) { off += w; tries = 0; continue; }
        if (retry_enospc && (w == -11 || w == -28 || w == -4)) {
            if (++tries > 1000) return -1;
            sleep_ms(1);
            continue;
        }
        if (w == -11 || w == -4) { sleep_ms(1); continue; }
        return -1;
    }
    return 0;
}

void _start_c(long *sp) {
    (void)sp;
    /* AF_INET=2, SOCK_STREAM=1 */
    int lfd = (int)sc3(SYS_socket, 2, 1, 0);
    if (lfd < 0) sc3(SYS_exit, 10, 0, 0);

    int one = 1;
    sc5(SYS_setsockopt, lfd, 1 /* SOL_SOCKET */, 2 /* SO_REUSEADDR */, (long)&one, 4);

    struct sockaddr_in sa;
    for (int i = 0; i < 16; i++) ((unsigned char *)&sa)[i] = 0;
    sa.sin_family = 2;
    /* port 39420 = 0x99FC -> network bytes 0x99, 0xFC */
    ((unsigned char *)&sa.sin_port)[0] = 0x99;
    ((unsigned char *)&sa.sin_port)[1] = 0xFC;
    /* 127.0.0.1 -> 7F 00 00 01 */
    ((unsigned char *)&sa.sin_addr)[0] = 127;
    ((unsigned char *)&sa.sin_addr)[1] = 0;
    ((unsigned char *)&sa.sin_addr)[2] = 0;
    ((unsigned char *)&sa.sin_addr)[3] = 1;

    if (sc3(SYS_bind, lfd, (long)&sa, 16) < 0) sc3(SYS_exit, 11, 0, 0);
    if (sc3(SYS_listen, lfd, 4, 0) < 0) sc3(SYS_exit, 12, 0, 0);

    /* Non-blocking listen socket so ppoll controls accept timeout cleanly */
    /* O_NONBLOCK = 04000 octal -> use fcntl? Simpler: block in accept after ppoll says readable on lfd */
    struct pollfd lp;
    lp.fd = lfd; lp.events = 1; lp.revents = 0;
    long tspec_accept[2] = {120, 0}; /* wait up to 120s for PC to connect */
    long ap = sc5(SYS_ppoll, (long)&lp, 1, (long)tspec_accept, 0, 0);
    if (ap <= 0 || !(lp.revents & 1)) sc3(SYS_exit, 13, 0, 0);
    int cfd = (int)sc3(SYS_accept, lfd, 0, 0);
    sc3(SYS_close, lfd, 0, 0);
    if (cfd < 0) sc3(SYS_exit, 14, 0, 0);

    const char dev[] = "/dev/stpgps";
    int fd = (int)sc4(SYS_openat, -100, (long)dev, (02 | 04000 | 02000000), 0);
    if (fd < 0) { sc3(SYS_close, cfd, 0, 0); sc3(SYS_exit, 15, 0, 0); }
    sc4(SYS_ioctl, fd, 11, 0, 0);
    sc4(SYS_ioctl, fd, 10, 0, 0);

    unsigned long t_start = now_ms();
    static unsigned char buf[16384];
    int alive = 1;
    while (alive) {
        if (now_ms() - t_start > 900000UL) break;
        struct pollfd pfd[2];
        pfd[0].fd = cfd; pfd[0].events = 1; pfd[0].revents = 0;
        pfd[1].fd = fd;  pfd[1].events = 1; pfd[1].revents = 0;
        long tspec[2] = {0, 200000000L};
        long pr = sc5(SYS_ppoll, (long)pfd, 2, (long)tspec, 0, 0);
        if (pr < 0) {
            if (pr == -4) continue;
            break;
        }
        if (pfd[0].revents & (1 | 0x10 | 0x08)) {
            long r = sc3(SYS_read, cfd, (long)buf, (long)sizeof(buf));
            if (r < 0) {
                if (r != -4 && r != -11) alive = 0;
            } else if (r == 0) {
                alive = 0;
            } else {
                if (write_all_n(fd, buf, r, 1) < 0) alive = 0;
            }
        }
        if (alive && (pfd[1].revents & (1 | 0x10))) {
            long r = sc3(SYS_read, fd, (long)buf, (long)sizeof(buf));
            if (r > 0) {
                if (write_all_n(cfd, buf, r, 0) < 0) alive = 0;
            }
        }
    }
    sc3(SYS_close, fd, 0, 0);
    sc3(SYS_close, cfd, 0, 0);
    sc3(SYS_exit, 0, 0, 0);
    for (;;) {}
}

__asm__(".global _start\n_start:\nmov x0, sp\nbl _start_c\nb .\n");
