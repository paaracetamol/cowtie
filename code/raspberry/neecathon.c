#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "pico/stdlib.h"
#include "hardware/uart.h"

#define GNSS_UART     uart0
#define GNSS_BAUD     9600
#define GNSS_TX_PIN   0   // Pico TX -> module RX
#define GNSS_RX_PIN   1   // Pico RX <- module TX

#define MAX_LINE      128
#define MAX_FIELDS    24
#define PRINT_RAW     0   // set to 1 to also print every raw NMEA sentence

// Constellation indexes
enum { C_GPS = 0, C_GLO, C_BDS, C_GAL, C_COUNT };
static const char *C_NAMES[C_COUNT] = { "GPS", "GLONASS", "BeiDou", "Galileo" };

typedef struct {
    // GGA
    int    quality;        // 0 = no fix
    double lat, lon, alt;
    int    sats_used;
    double hdop;
    char   time[11];       // hhmmss.sss
    // RMC
    bool   rmc_valid;
    char   date[7];        // ddmmyy
    double speed_kmh;
    double course;
    // GSA
    int    fix_type;       // 1 = none, 2 = 2D, 3 = 3D
    double pdop, vdop;
    // GSV
    int    in_view[C_COUNT];
    int    snr_max[C_COUNT];
} gnss_state_t;

static gnss_state_t g;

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

// "$GPGSV" -> constellation index, or -1
static int constellation(const char *header) {
    if (!strncmp(header + 1, "GP", 2)) return C_GPS;
    if (!strncmp(header + 1, "GL", 2)) return C_GLO;
    if (!strncmp(header + 1, "GB", 2) || !strncmp(header + 1, "BD", 2)) return C_BDS;
    if (!strncmp(header + 1, "GA", 2)) return C_GAL;
    return -1;
}

static void process_line(const char *line) {
    if (!checksum_ok(line)) return;

#if PRINT_RAW
    printf("RAW: %s\n", line);
#endif

    char buf[MAX_LINE];
    strncpy(buf, line, MAX_LINE - 1);
    buf[MAX_LINE - 1] = '\0';
    char *star = strchr(buf, '*');
    if (star) *star = '\0';          // drop checksum

    char *f[MAX_FIELDS];
    int n = split_fields(buf, f, MAX_FIELDS);

    if (strlen(f[0]) != 6) return;
    const char *type = f[0] + 3;

    // ---- GGA: position, altitude, satellites used ----
    if (!strcmp(type, "GGA") && n >= 10) {
        strncpy(g.time, f[1], sizeof(g.time) - 1);
        g.time[sizeof(g.time) - 1] = '\0';
        g.quality   = f[6][0] ? atoi(f[6]) : 0;
        g.sats_used = atoi(f[7]);
        g.hdop      = atof(f[8]);
        if (g.quality > 0) {
            g.lat = to_decimal(f[2], f[3][0]);
            g.lon = to_decimal(f[4], f[5][0]);
            g.alt = atof(f[9]);
        }
    }

    // ---- RMC: date, speed, course ----
    else if (!strcmp(type, "RMC") && n >= 10) {
        g.rmc_valid = (f[2][0] == 'A');
        strncpy(g.date, f[9], sizeof(g.date) - 1);
        g.date[sizeof(g.date) - 1] = '\0';
        if (g.rmc_valid) {
            g.speed_kmh = atof(f[7]) * 1.852;   // knots -> km/h
            g.course    = atof(f[8]);
        }
    }

    // ---- GSA: fix type and DOP ----
    else if (!strcmp(type, "GSA") && n >= 18) {
        g.fix_type = atoi(f[2]);
        g.pdop = atof(f[15]);
        g.vdop = atof(f[17]);
    }

    // ---- GSV: satellites in view + best signal ----
    else if (!strcmp(type, "GSV") && n >= 4) {
        int c = constellation(f[0]);
        if (c < 0) return;
        if (atoi(f[2]) == 1) g.snr_max[c] = 0;   // first message of a cycle
        g.in_view[c] = atoi(f[3]);
        for (int i = 7; i < n && i <= 19; i += 4) {   // SNR is every 4th field
            int snr = atoi(f[i]);
            if (snr > g.snr_max[c]) g.snr_max[c] = snr;
        }
    }
}

static void print_summary(void) {
    const char *fix_str = (g.fix_type == 3) ? "3D" :
                          (g.fix_type == 2) ? "2D" : "none";

    printf("\n========== GNSS ==========\n");

    if (strlen(g.time) >= 6 && strlen(g.date) >= 6) {
        printf("UTC     : 20%.2s-%.2s-%.2s  %.2s:%.2s:%.2s\n",
               g.date + 4, g.date + 2, g.date,
               g.time, g.time + 2, g.time + 4);
    } else {
        printf("UTC     : waiting for time...\n");
    }

    printf("Fix     : %s (quality %d)\n", fix_str, g.quality);

    if (g.quality > 0) {
        printf("Lat/Lon : %.6f, %.6f\n", g.lat, g.lon);
        printf("Altitude: %.1f m\n", g.alt);
        printf("Speed   : %.1f km/h   Course: %.1f deg\n", g.speed_kmh, g.course);
        printf("Map     : https://maps.google.com/?q=%.6f,%.6f\n", g.lat, g.lon);
    } else {
        printf("Position: no fix yet\n");
    }

    printf("Sats    : %d used\n", g.sats_used);
    printf("In view : ");
    int total = 0;
    for (int i = 0; i < C_COUNT; i++) {
        if (g.in_view[i]) {
            printf("%s %d (best SNR %d)  ", C_NAMES[i], g.in_view[i], g.snr_max[i]);
            total += g.in_view[i];
        }
    }
    if (!total) printf("none");
    printf("\n");
    printf("DOP     : HDOP %.2f  PDOP %.2f  VDOP %.2f\n", g.hdop, g.pdop, g.vdop);
}

int main(void) {
    stdio_init_all();
    sleep_ms(2000);   // give USB serial time to connect

    uart_init(GNSS_UART, GNSS_BAUD);
    gpio_set_function(GNSS_TX_PIN, GPIO_FUNC_UART);
    gpio_set_function(GNSS_RX_PIN, GPIO_FUNC_UART);
    uart_set_format(GNSS_UART, 8, 1, UART_PARITY_NONE);

    memset(&g, 0, sizeof(g));

    char line[MAX_LINE];
    int idx = 0;
    uint32_t last_print = 0;
    uint32_t last_rx = to_ms_since_boot(get_absolute_time());

    printf("L76K GNSS reader started\n");

    while (true) {
        while (uart_is_readable(GNSS_UART)) {
            char c = uart_getc(GNSS_UART);
            last_rx = to_ms_since_boot(get_absolute_time());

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

        uint32_t now = to_ms_since_boot(get_absolute_time());

        if (now - last_rx > 5000) {
            printf("No data from module for 5 s - check wiring (TX->GP1, GND) and power\n");
            last_rx = now;
        }

        if (now - last_print >= 1000) {            // print once per second
            last_print = now;
            print_summary();
        }
    }
}