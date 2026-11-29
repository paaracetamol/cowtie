#include "pico/stdlib.h"
#include "pico/cyw43_arch.h"

int main(void) {
    if (cyw43_arch_init()) return 1;
    bool on = false;
    for (;;) {
        cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, on = !on);
        sleep_ms(500);
    }
}
