#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "pico/stdlib.h"
#include "hardware/uart.h"

#define GNSS_UART     uart0
#define GNSS_BAUD     9600
#define GNSS_TX_PIN   0   // Pico TX -> module RX
#define GNSS_RX_PIN   1   // Pico RX <- module TX

#define PRINT_RAW 0   // set to 1 to also print every raw NMEA sentence

#define MAX_LINE      128
#define MAX_FIELDS    24

// ddmm.mmmm (or dddmm.mmmm) -> signed decimal degrees
static double to_decimal(const char *v, char hemi) {
    if (!v[0]) return 0.0;
    double raw = atof(v);
    int deg = (int)(raw / 100.0);
    double dec = deg + (raw - deg * 100.0) / 60.0;
    return (hemi == 'S' || hemi == 'W') ? -dec : dec;
}

// Line looks like: $GNGGA,....*7A
static bool checksum_ok(const char *line) {
    if (line[0] != '$') return false;
    const char *star = strchr(line, '*');
    if (!star || strlen(star) < 3) return false;
    uint8_t calc = 0;
    for (const char *p = line + 1; p < star; p++) calc ^= (uint8_t)*p;
    return calc == (uint8_t)strtol(star + 1, NULL, 16);
}

// Split in place on commas, keeping empty fields (strtok would skip them)
static int split_fields(char *s, char *fields[], int max) {
    int n = 0;
    fields[n++] = s;
    for (; *s && n < max; s++) {
        if (*s == ',') {
            *s = '\0';
            fields[n++] = s + 1;
        }
    }
    return n;
}

static void process_line(const char *line) {
    if (!checksum_ok(line)) return;

    char buf[MAX_LINE];
    strncpy(buf, line, MAX_LINE - 1);
    buf[MAX_LINE - 1] = '\0';
    char *star = strchr(buf, '*');
    if (star) *star = '\0';          // drop checksum

    char *f[MAX_FIELDS];
    int n = split_fields(buf, f, MAX_FIELDS);

    // f[0] = "$GNGGA" / "$GPGGA" etc. -> compare last 3 letters
    if (strlen(f[0]) == 6 && strcmp(f[0] + 3, "GGA") == 0 && n >= 10) {
        int quality = f[6][0] ? atoi(f[6]) : 0;
        if (quality == 0) {
            printf("No fix yet, satellites in use: %s\n", f[7]);
        } else {
            printf("Lat: %.6f  Lon: %.6f  Alt: %s m  Sats: %s  HDOP: %s\n",
                   to_decimal(f[2], f[3][0]),
                   to_decimal(f[4], f[5][0]),
                   f[9], f[7], f[8]);
        }
    }
}

int main(void) {
    stdio_init_all();
    sleep_ms(2000);   // give USB serial time to connect

    uart_init(GNSS_UART, GNSS_BAUD);
    gpio_set_function(GNSS_TX_PIN, GPIO_FUNC_UART);
    gpio_set_function(GNSS_RX_PIN, GPIO_FUNC_UART);
    uart_set_format(GNSS_UART, 8, 1, UART_PARITY_NONE);

    char line[MAX_LINE];
    int idx = 0;

    while (true) {
        while (uart_is_readable(GNSS_UART)) {
            char c = uart_getc(GNSS_UART);

            if (c == '$') idx = 0;                 // start of a new sentence
            if (c == '\n' || c == '\r') {
                if (idx > 0) {
                    line[idx] = '\0';
                    process_line(line);
                    idx = 0;
                }
            } else if (idx < MAX_LINE - 1) {
                line[idx++] = c;
            }
        }
    }
}