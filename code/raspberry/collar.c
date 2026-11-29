// CowTie collar on a Pico W: joins WiFi and posts a reading to the server
// (see server/PAYLOAD.md). Position comes from an L76K GNSS on UART0 (GP0/GP1);
// without a fix it sends fix:false. Temperature, battery and activity are still
// fake. The LED blinks each time the server accepts a reading. The server reply sets the next interval:
// 1 s while the cow is open in the dashboard, otherwise 30 s.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pico/stdlib.h"
#include "pico/cyw43_arch.h"
#include "hardware/uart.h"
#include "lwip/tcp.h"
#include "lwip/ip_addr.h"

#ifndef WIFI_SSID
#define WIFI_SSID "iPhone"
#endif
#ifndef WIFI_PASS
#define WIFI_PASS "manopila"
#endif
#ifndef SERVER_IP
#define SERVER_IP "172.20.10.3"  // laptop on the hotspot; check with `ip -4 addr`
#endif
#define SERVER_PORT 8000
#define GNSS_UART uart0
#define GNSS_BAUD 9600
#define GNSS_TX_PIN 0  // Pico TX -> module RX
#define GNSS_RX_PIN 1  // Pico RX <- module TX
#define FIX_MAX_AGE_US 5000000  // a fix older than this (module stopped talking) counts as no fix

// ---- GNSS: parse $xxGGA sentences into the latest fix ----
static struct {
    bool fix;
    double lat, lon, alt, hdop;
    int sats;
    uint64_t at_us;  // when the last GGA arrived
} gnss;

static double to_decimal(const char *v, char hemi) {  // ddmm.mmmm -> signed degrees
    double raw = atof(v);
    int deg = (int)(raw / 100.0);
    double dec = deg + (raw - deg * 100.0) / 60.0;
    return (hemi == 'S' || hemi == 'W') ? -dec : dec;
}

static bool checksum_ok(const char *line) {
    const char *star = strchr(line, '*');
    if (line[0] != '$' || !star || strlen(star) < 3) return false;
    uint8_t calc = 0;
    for (const char *p = line + 1; p < star; p++) calc ^= (uint8_t)*p;
    return calc == (uint8_t)strtol(star + 1, NULL, 16);
}

static void gnss_line(char *line) {
    if (!checksum_ok(line)) return;
    *strchr(line, '*') = 0;
    char *f[16];
    int n = 0;
    f[n++] = line;
    for (char *p = line; *p && n < 16; p++)  // split on commas, keeping empty fields
        if (*p == ',') *p = 0, f[n++] = p + 1;
    if (n < 10 || strlen(f[0]) != 6 || strcmp(f[0] + 3, "GGA")) return;
    gnss.at_us = time_us_64();
    gnss.sats = atoi(f[7]);
    gnss.fix = atoi(f[6]) > 0 && f[2][0] && f[4][0];
    if (gnss.fix) {
        gnss.lat = to_decimal(f[2], f[3][0]);
        gnss.lon = to_decimal(f[4], f[5][0]);
        gnss.hdop = atof(f[8]);
        gnss.alt = atof(f[9]);
    }
}

// Drain the UART. Its FIFO holds 32 chars (~30 ms at 9600 baud), so every wait loop calls this.
static void gnss_poll(void) {
    static char line[128];
    static int idx = 0;
    while (uart_is_readable(GNSS_UART)) {
        char c = uart_getc(GNSS_UART);
        if (c == '$') idx = 0;
        if (c == '\n' || c == '\r') {
            if (idx > 0) line[idx] = 0, gnss_line(line);
            idx = 0;
        } else if (idx < (int)sizeof line - 1) {
            line[idx++] = c;
        }
    }
}

static void idle_ms(int ms) {  // sleep while keeping the GNSS UART drained
    absolute_time_t until = make_timeout_time_ms(ms);
    while (!time_reached(until)) gnss_poll(), sleep_ms(5);
}

typedef struct {
    char rx[1024];
    int len;
    volatile bool done;
    const char *tx;
} http_t;

static err_t on_recv(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t err) {
    http_t *h = arg;
    if (!p) {  // server closed: response complete
        tcp_arg(pcb, NULL);
        tcp_close(pcb);
        h->done = true;
        return ERR_OK;
    }
    int n = pbuf_copy_partial(p, h->rx + h->len, sizeof h->rx - 1 - h->len, 0);
    h->len += n;
    h->rx[h->len] = 0;
    tcp_recved(pcb, p->tot_len);
    pbuf_free(p);
    return ERR_OK;
}

static err_t on_connected(void *arg, struct tcp_pcb *pcb, err_t err) {
    http_t *h = arg;
    tcp_write(pcb, h->tx, strlen(h->tx), TCP_WRITE_FLAG_COPY);
    tcp_output(pcb);
    return ERR_OK;
}

static void on_err(void *arg, err_t err) {
    if (arg) ((http_t *)arg)->done = true;  // pcb already freed by lwIP
}

// Blocking HTTP request. Returns the response body or NULL.
static char *http(http_t *h, const char *method, const char *path, const char *body) {
    static char req[1024];
    snprintf(req, sizeof req,
             "%s %s HTTP/1.0\r\nHost: " SERVER_IP "\r\nContent-Type: application/json\r\n"
             "Content-Length: %d\r\nConnection: close\r\n\r\n%s",
             method, path, body ? (int)strlen(body) : 0, body ? body : "");
    memset(h, 0, sizeof *h);
    h->tx = req;
    ip_addr_t ip;
    ipaddr_aton(SERVER_IP, &ip);

    cyw43_arch_lwip_begin();
    struct tcp_pcb *pcb = tcp_new_ip_type(IPADDR_TYPE_V4);
    if (!pcb) { cyw43_arch_lwip_end(); return NULL; }
    tcp_arg(pcb, h);
    tcp_recv(pcb, on_recv);
    tcp_err(pcb, on_err);
    err_t e = tcp_connect(pcb, &ip, SERVER_PORT, on_connected);
    cyw43_arch_lwip_end();
    if (e != ERR_OK) return NULL;

    absolute_time_t until = make_timeout_time_ms(5000);
    while (!h->done && !time_reached(until)) gnss_poll(), sleep_ms(5);
    if (!h->done) {  // timeout: drop the connection
        cyw43_arch_lwip_begin();
        tcp_arg(pcb, NULL);
        tcp_abort(pcb);
        cyw43_arch_lwip_end();
        return NULL;
    }
    char *b = strstr(h->rx, "\r\n\r\n");
    return (b && strncmp(h->rx + 9, "20", 2) == 0) ? b + 4 : NULL;  // 200/201 only
}

static long long json_int(const char *s, const char *key) {
    const char *p = strstr(s, key);
    return p ? atoll(p + strlen(key)) : -1;
}

static void led(bool on) { cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, on); }

int main(void) {
    stdio_init_all();
    for (int i = 0; i < 30 && !stdio_usb_connected(); i++) sleep_ms(100);  // let a serial monitor attach
    printf("collar boot\n");
    uart_init(GNSS_UART, GNSS_BAUD);
    gpio_set_function(GNSS_TX_PIN, GPIO_FUNC_UART);
    gpio_set_function(GNSS_RX_PIN, GPIO_FUNC_UART);
    if (cyw43_arch_init()) { printf("cyw43 init failed\n"); return 1; }
    cyw43_arch_enable_sta_mode();

    uint8_t mac[6];
    cyw43_hal_get_mac(0, mac);
    char id[16];
    snprintf(id, sizeof id, "CT-%02X%02X%02X", mac[3], mac[4], mac[5]);

    static http_t h;
    long long base_ts = 0;  // server clock at base_us; the Pico has no RTC
    uint64_t base_us = 0;
    int interval = 30;
    long long last_ts = 0;
    int batt_mv = 4150;
    srand(mac[5] | (uint32_t)time_us_64());

    for (;;) {
        if (cyw43_tcpip_link_status(&cyw43_state, CYW43_ITF_STA) != CYW43_LINK_UP) {
            printf("%s: joining %s\n", id, WIFI_SSID);
            int r = cyw43_arch_wifi_connect_timeout_ms(WIFI_SSID, WIFI_PASS, CYW43_AUTH_WPA2_AES_PSK, 30000);
            printf("join result %d (status %d)\n", r, cyw43_wifi_link_status(&cyw43_state, CYW43_ITF_STA));
            if (r) {
                idle_ms(2000);
                continue;
            }
        }
        if (!base_ts) {
            char *b = http(&h, "GET", "/api/sim", NULL);
            long long now = b ? json_int(b, "\"now\":") : -1;
            if (now <= 0) { printf("no clock from server\n"); idle_ms(2000); continue; }
            base_ts = now, base_us = time_us_64();
        }

        uint64_t t0 = time_us_64();
        long long ts = base_ts + (long long)((t0 - base_us) / 1000000);
        if (ts <= last_ts) ts = last_ts + 1;  // resync uses whole seconds and can step back; seq must stay unique
        // Fake sensors until NTC/accelerometer are wired.
        int dt = last_ts ? (int)(ts - last_ts) : interval;  // activity must cover the time since the last reading
        last_ts = ts;
        int rest = dt * (40 + rand() % 30) / 100, walk = dt * (rand() % 10) / 100, graze = dt - rest - walk;
        batt_mv -= rand() % 3 == 0;  // slow fake discharge
        if (batt_mv < 3500) batt_mv = 4150;
        bool fix = gnss.fix && t0 - gnss.at_us < FIX_MAX_AGE_US;
        char pos[96];
        if (fix)
            snprintf(pos, sizeof pos, "\"fix\":true,\"lat\":%.7f,\"lon\":%.7f,\"alt\":%.1f,\"hdop\":%.1f,",
                     gnss.lat, gnss.lon, gnss.alt, gnss.hdop);
        else
            snprintf(pos, sizeof pos, "\"fix\":false,");
        char body[512];
        // seq = ts: unique across reboots without flash, as long as we send at most 1/s
        snprintf(body, sizeof body,
                 "{\"v\":1,\"collar_id\":\"%s\",\"seq\":%lld,\"ts\":%lld,%s\"sats\":%d,"
                 "\"temp_c\":%.1f,\"batt_mv\":%d,\"rest_s\":%d,\"graze_s\":%d,\"walk_s\":%d,"
                 "\"profile\":{\"name\":\"Pico\",\"breed\":\"Holstein\",\"birth_date\":\"2022-03-14\","
                 "\"notes\":\"Pico W test collar, fake temperature/battery/activity\"}}",
                 id, ts, ts, pos, t0 - gnss.at_us < FIX_MAX_AGE_US ? gnss.sats : 0,
                 31.0 + (rand() % 20) / 10.0, batt_mv, rest, graze, walk);

        char *b = http(&h, "POST", "/api/telemetry", body);
        if (b) led(true), idle_ms(200), led(false);  // blink = the server accepted the reading

        if (b) {
            long long iv = json_int(b, "\"interval\":"), now = json_int(b, "\"now\":");
            if (iv > 0) interval = (int)iv;
            if (now > 0) base_ts = now, base_us = time_us_64();  // resync, the crystal drifts
        }
        printf("%s seq=%lld %s next=%ds gnss=%s sats=%d\n", id, ts, b ? "ok" : "FAILED", interval,
               fix ? "fix" : (gnss.at_us ? "no fix" : "silent"), gnss.sats);
        // ponytail: a failed reading is dropped, not buffered; add a RAM queue when GNSS data matters

        uint64_t next = t0 + (uint64_t)interval * 1000000;
        char path[32];
        snprintf(path, sizeof path, "/api/collar/%s", id);
        while (time_us_64() < next) {
            idle_ms(1000);
            if (interval == 1) continue;
            // ponytail: polls every second even in slow mode; fine on WiFi, a battery collar would need push/LoRa downlink
            char *r = http(&h, "GET", path, NULL);
            if (r && json_int(r, "\"interval\":") == 1) {  // just opened in a dashboard: report now
                interval = 1;
                break;
            }
        }
    }
}
