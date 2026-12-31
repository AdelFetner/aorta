/* Serial lines for Modbus RTU: opening one in raw mode, and moving bytes without waiting. */
#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <termios.h>
#include <unistd.h>

static speed_t speed(uint32_t baud) {
    switch (baud) {
        case 1200: return B1200;
        case 2400: return B2400;
        case 4800: return B4800;
        case 9600: return B9600;
        case 19200: return B19200;
        case 38400: return B38400;
        case 57600: return B57600;
        case 115200: return B115200;
        case 230400: return B230400;
        default: return 0;
    }
}

int32_t aorta_serial_knows(uint32_t baud) { return speed(baud) != 0; }

/* The descriptor, or an error number below zero. Parity: 0 none, 1 odd, 2 even. */
int32_t aorta_serial_open(const uint8_t *path, size_t len, uint32_t baud, uint32_t parity, uint32_t stop_bits) {
    char name[512];
    if (len == 0 || len >= sizeof name || memchr(path, 0, len) || !speed(baud)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    int fd = open(name, O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return -errno;
    struct termios t;
    if (tcgetattr(fd, &t) != 0) goto bad;
    cfmakeraw(&t);
    t.c_cflag |= CLOCAL | CREAD;
    t.c_cflag &= ~(unsigned)(PARENB | PARODD | CSTOPB | CRTSCTS);
    if (parity) t.c_cflag |= PARENB;
    if (parity == 1) t.c_cflag |= PARODD;
    if (stop_bits == 2) t.c_cflag |= CSTOPB;
    t.c_cc[VMIN] = 1;
    t.c_cc[VTIME] = 0;
    cfsetispeed(&t, speed(baud));
    cfsetospeed(&t, speed(baud));
    if (tcsetattr(fd, TCSANOW, &t) != 0) goto bad;
    tcflush(fd, TCIOFLUSH);
    return fd;
bad:;
    int e = errno;
    close(fd);
    return -e;
}

/* Bytes moved, 0 when it would have to wait, or an error number below zero. */
int64_t aorta_serial_read(int32_t fd, uint8_t *out, size_t len) {
    ssize_t n = read(fd, out, len);
    if (n > 0) return n;
    if (n == 0) return -EIO;
    return errno == EAGAIN || errno == EINTR ? 0 : -errno;
}

int64_t aorta_serial_write(int32_t fd, const uint8_t *data, size_t len) {
    ssize_t n = write(fd, data, len);
    if (n >= 0) return n;
    return errno == EAGAIN || errno == EINTR ? 0 : -errno;
}
