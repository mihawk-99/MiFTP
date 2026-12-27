// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include "drag.h"
#include <string.h>
#include <sys/random.h>
#include <systemd/sd-bus.h>

// KDE's drop jobs can return the actual directory via the same protocol
// KIO uses for extracting a selection. Use a private bus connection and a
// non-enumerable, one-use object path, scoped to the current drag.
static int receive(sd_bus_message *call, void *userdata, sd_bus_error *error)
{
    struct drag *d = userdata;
    if (!d->active || !d->dropped || !d->addressed || d->destination[0] ||
        sd_bus_message_is_method_call(call, "org.kde.ark.DndExtract", "extractSelectedFilesTo") <= 0 ||
        !sd_bus_message_get_path(call) || strcmp(sd_bus_message_get_path(call), d->path) ||
        sd_bus_message_has_signature(call, "s") <= 0) return 0;
    const char *path = NULL;
    if (sd_bus_message_read(call, "s", &path) <= 0 || !path || !*path ||
        strlen(path) >= sizeof d->destination) return 0;
    SDL_strlcpy(d->destination, path, sizeof d->destination);
    sd_bus_reply_method_return(call, "");
    return 1;
}

void kde_stop(struct drag *d)
{
    if (d->bus) d->bus = sd_bus_close_unref(d->bus);
    d->service = NULL;
}

void kde_offer(struct drag *d)
{
    const char *desktop = SDL_getenv("XDG_CURRENT_DESKTOP");
    // Advertising text/uri-list alongside these types makes Qt read it
    // synchronously during hover. Offer just one protocol per drag.
    if ((!desktop || !SDL_strcasestr(desktop, "KDE")) && !SDL_getenv("KDE_FULL_SESSION")) return;
    unsigned char id[16];
    sd_bus *bus = NULL;
    if (getrandom(id, sizeof id, GRND_NONBLOCK) != sizeof id || sd_bus_open_user(&bus) < 0) return;
    d->bus = bus;
    if (sd_bus_get_unique_name(bus, &d->service) < 0 ||
        sd_bus_add_filter(bus, NULL, receive, d) < 0) {
        kde_stop(d);
        return;
    }
    size_t n = SDL_strlcpy(d->path, "/io/github/mihawk99/MiFTP/Drop/", sizeof d->path);
    for (size_t i = 0; i < sizeof id; ++i)
        n += SDL_snprintf(d->path + n, sizeof d->path - n, "%02x", id[i]);
}

void kde_step(struct drag *d)
{
    if (!d->bus) return;
    // KIO can complete the compositor handshake just before the bus call.
    for (int i = 0; i < 8 && sd_bus_process(d->bus, NULL) > 0; ++i) {}
    if (d->destination[0]) d->result = DRAG_DIRECT;
    else if (d->dropped)
        d->result = SDL_GetTicks() - d->dropped < 3000 ? DRAG_ACTIVE : DRAG_ERROR;
}

int miftp_drag_destination(struct drag *d, char *buffer, size_t capacity)
{
    if (!d || !capacity || !d->destination[0]) return 0;
    size_t n = SDL_strlcpy(buffer, d->destination, capacity);
    d->destination[0] = 0;
    return n < capacity ? (int)n : 0;
}
