// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include "drag.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/input-event-codes.h>
#include <pthread.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-client.h>

// SDL does not expose the input serial needed by start_drag. A second
// pointer on the same client/seat observes the actual press on our surface.
// All our protocol objects live on a private queue dispatched by the UI.
struct output { int fd; size_t offset; };
struct wl_source {
    struct wl_display *display;
    struct wl_surface *origin;
    struct wl_event_queue *queue;
    struct wl_registry *registry;
    struct wl_seat *seat;
    struct wl_pointer *pointer;
    struct wl_data_device_manager *manager;
    struct wl_data_device *device;
    struct wl_data_source *source;
    uint32_t seat_id, manager_id, press;
    bool focus, finished, removed;
    uint64_t drop_time;
    struct output pipes[8];
    unsigned count;
};

static void entered(void *data, struct wl_pointer *p, uint32_t serial, struct wl_surface *surface,
                    wl_fixed_t x, wl_fixed_t y)
{
    struct wl_source *s = data;
    s->focus = surface == s->origin;
}

static void left(void *data, struct wl_pointer *p, uint32_t serial, struct wl_surface *surface)
{
    struct wl_source *s = data;
    s->focus = false;
    s->press = 0;
}

static void pressed(void *data, struct wl_pointer *p, uint32_t serial, uint32_t time,
                    uint32_t button, uint32_t state)
{
    struct wl_source *s = data;
    if (button == BTN_LEFT)
        s->press = s->focus && state == WL_POINTER_BUTTON_STATE_PRESSED ? serial : 0;
}

static void moved(void *data, struct wl_pointer *p, uint32_t time, wl_fixed_t x, wl_fixed_t y) {}
static void axis(void *data, struct wl_pointer *p, uint32_t time, uint32_t a, wl_fixed_t v) {}
static const struct wl_pointer_listener pointer_listener = {
    .enter = entered, .leave = left, .motion = moved, .button = pressed, .axis = axis
};

static void capabilities(void *data, struct wl_seat *seat, uint32_t caps)
{
    struct wl_source *s = data;
    if ((caps & WL_SEAT_CAPABILITY_POINTER) && !s->pointer) {
        s->pointer = wl_seat_get_pointer(seat);
        wl_pointer_add_listener(s->pointer, &pointer_listener, s);
    } else if (!(caps & WL_SEAT_CAPABILITY_POINTER) && s->pointer) {
        wl_pointer_release(s->pointer);
        s->pointer = NULL;
        s->press = 0;
    }
}

static void seat_name(void *data, struct wl_seat *seat, const char *name) {}
static const struct wl_seat_listener seat_listener = {
    .capabilities = capabilities, .name = seat_name
};

static void global(void *data, struct wl_registry *registry, uint32_t id, const char *iface, uint32_t version)
{
    struct wl_source *s = data;
    if (!strcmp(iface, "wl_seat") && !s->seat && version >= 3) {
        s->seat_id = id;
        s->seat = wl_registry_bind(registry, id, &wl_seat_interface, 3);
        wl_seat_add_listener(s->seat, &seat_listener, s);
    } else if (!strcmp(iface, "wl_data_device_manager") && !s->manager && version >= 3) {
        s->manager_id = id;
        s->manager = wl_registry_bind(registry, id, &wl_data_device_manager_interface, 3);
    }
}

static void global_removed(void *data, struct wl_registry *registry, uint32_t id)
{
    struct wl_source *s = data;
    if (s->seat_id == id || s->manager_id == id) s->removed = true;
}

static const struct wl_registry_listener registry_listener = {
    .global = global, .global_remove = global_removed
};

static void target(void *data, struct wl_data_source *src, const char *mime) {}
static void action(void *data, struct wl_data_source *src, uint32_t action) {}
static void cancelled(void *data, struct wl_data_source *src)
{
    ((struct drag *)data)->result = DRAG_CANCELLED;
}

static void dropped(void *data, struct wl_data_source *src)
{
    struct drag *d = data;
    struct wl_source *s = d->platform;
    d->dropped = s->drop_time = SDL_GetTicks();
}

static void finished(void *data, struct wl_data_source *src)
{
    struct drag *d = data;
    ((struct wl_source *)d->platform)->finished = true;
}

// A receiver may close the pipe while we are downloading. Suppress only
// SIGPIPE from this thread's own write, leaving process signal policy intact.
static ssize_t send_pipe(int fd, const void *buffer, size_t length)
{
    sigset_t mask, previous, pending;
    sigemptyset(&mask);
    sigaddset(&mask, SIGPIPE);
    if (pthread_sigmask(SIG_BLOCK, &mask, &previous) != 0) { errno = EPIPE; return -1; }
    bool queued = sigpending(&pending) < 0 || sigismember(&pending, SIGPIPE);
    ssize_t n = write(fd, buffer, length);
    int saved = errno;
    if (n < 0 && saved == EPIPE && !queued) {
        const struct timespec zero = {0};
        while (sigtimedwait(&mask, NULL, &zero) < 0 && errno == EINTR) {}
    }
    pthread_sigmask(SIG_SETMASK, &previous, NULL);
    errno = saved;
    return n;
}

// Never block the window thread on a receiver. Qt may ask for the URI
// list more than once, including while the pointer is over the target.
static void requested(void *data, struct wl_data_source *src, const char *mime, int32_t fd)
{
    struct drag *d = data;
    struct wl_source *s = d->platform;
    int flags = fcntl(fd, F_GETFL);
    if (flags >= 0 && fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0) {
        if (!d->service && !strcmp(mime, URI_LIST) && s->count < SDL_arraysize(s->pipes)) {
            d->requested = true;
            s->pipes[s->count++] = (struct output){fd, 0};
            return;
        }
        if (d->service && (!strcmp(mime, KDE_SERVICE) || !strcmp(mime, KDE_PATH))) {
            const char *value = !strcmp(mime, KDE_SERVICE) ? d->service : d->path;
            if (send_pipe(fd, value, strlen(value)) == (ssize_t)strlen(value) && value == d->path)
                d->addressed = true;
        } else if (!strcmp(mime, KDE_COPY)) {
            ssize_t written = send_pipe(fd, "0", 1);
            (void)written;
        }
    }
    close(fd);
}

static const struct wl_data_source_listener source_listener = {
    .target = target, .send = requested, .cancelled = cancelled,
    .dnd_drop_performed = dropped, .dnd_finished = finished, .action = action
};

// SDL's original data device still owns inbound drops and clipboard handling.
static void offer(void *data, struct wl_data_device *device, struct wl_data_offer *offer)
{
    wl_data_offer_destroy(offer);
}
static void enter(void *data, struct wl_data_device *dev, uint32_t serial,
                  struct wl_surface *surf, wl_fixed_t x, wl_fixed_t y, struct wl_data_offer *id) {}
static void leave(void *data, struct wl_data_device *dev) {}
static void motion(void *data, struct wl_data_device *dev, uint32_t t, wl_fixed_t x, wl_fixed_t y) {}
static void drop(void *data, struct wl_data_device *dev) {}
static void selection(void *data, struct wl_data_device *dev, struct wl_data_offer *offer) {}
static const struct wl_data_device_listener device_listener = {
    .data_offer = offer, .enter = enter, .leave = leave, .motion = motion,
    .drop = drop, .selection = selection
};

bool wayland_open(struct drag *d)
{
    struct wl_source *s = d->platform = calloc(1, sizeof *s);
    if (!s) return false;
    SDL_PropertiesID props = SDL_GetWindowProperties(d->window);
    s->display = SDL_GetPointerProperty(props, SDL_PROP_WINDOW_WAYLAND_DISPLAY_POINTER, NULL);
    s->origin = SDL_GetPointerProperty(props, SDL_PROP_WINDOW_WAYLAND_SURFACE_POINTER, NULL);
    if (!s->display || !s->origin) return false;
    s->queue = wl_display_create_queue(s->display);
    if (!s->queue) return false;
    struct wl_display *wrapper = wl_proxy_create_wrapper(s->display);
    if (!wrapper) return false;
    wl_proxy_set_queue((struct wl_proxy *)wrapper, s->queue);
    s->registry = wl_display_get_registry(wrapper);
    wl_proxy_wrapper_destroy(wrapper);
    if (!s->registry) return false;
    wl_registry_add_listener(s->registry, &registry_listener, s);
    if (wl_display_roundtrip_queue(s->display, s->queue) < 0 || !s->seat || !s->manager) return false;
    if (wl_display_roundtrip_queue(s->display, s->queue) < 0) return false;
    wl_display_flush(s->display);
    return true;
}

bool wayland_start(struct drag *d)
{
    struct wl_source *s = d->platform;
    wl_display_dispatch_queue_pending(s->display, s->queue);
    if (!s->press || s->removed) return false;
    s->source = wl_data_device_manager_create_data_source(s->manager);
    s->device = wl_data_device_manager_get_data_device(s->manager, s->seat);
    if (!s->source || !s->device) return false;
    wl_data_device_add_listener(s->device, &device_listener, d);
    wl_data_source_add_listener(s->source, &source_listener, d);
    if (d->service) {
        wl_data_source_offer(s->source, KDE_SERVICE);
        wl_data_source_offer(s->source, KDE_PATH);
    } else {
        wl_data_source_offer(s->source, KDE_COPY);
        wl_data_source_offer(s->source, URI_LIST);
    }
    wl_data_source_set_actions(s->source, WL_DATA_DEVICE_MANAGER_DND_ACTION_COPY);
    wl_data_device_start_drag(s->device, s->source, s->origin, NULL, s->press);
    wl_display_flush(s->display);
    s->press = 0;
    s->drop_time = 0;
    s->finished = false;
    return true;
}

void wayland_step(struct drag *d)
{
    struct wl_source *s = d->platform;
    if (wl_display_dispatch_queue_pending(s->display, s->queue) < 0 || s->removed) {
        d->result = DRAG_ERROR;
        return;
    }
    if (!d->active || d->result != DRAG_ACTIVE) return;
    if (d->ready) {
        for (unsigned i = 0; i < s->count; ) {
            struct output *out = &s->pipes[i];
            ssize_t n = send_pipe(out->fd, d->uris + out->offset, d->size - out->offset);
            if (n > 0) out->offset += n;
            if (out->offset == d->size) d->sent = true;
            else if (n > 0 || (n < 0 && (errno == EAGAIN || errno == EINTR))) {
                i++;
                continue;
            }
            close(out->fd);
            *out = s->pipes[--s->count];
        }
    }
    if (s->finished && !s->count) d->result = d->sent ? DRAG_DONE : DRAG_CANCELLED;
    if (s->drop_time && SDL_GetTicks() - s->drop_time > 30000) d->result = DRAG_ERROR;
}

void wayland_stop(struct drag *d)
{
    struct wl_source *s = d->platform;
    while (s->count) close(s->pipes[--s->count].fd);
    if (s->source) wl_data_source_destroy(s->source);
    if (s->device) wl_data_device_release(s->device);
    s->source = NULL;
    s->device = NULL;
    wl_display_flush(s->display);
}

void wayland_close(struct drag *d)
{
    struct wl_source *s = d->platform;
    if (!s) return;
    if (s->pointer) wl_pointer_release(s->pointer);
    if (s->seat) wl_seat_destroy(s->seat);
    if (s->manager) wl_data_device_manager_destroy(s->manager);
    if (s->registry) wl_registry_destroy(s->registry);
    if (s->queue) wl_event_queue_destroy(s->queue);
    free(s);
    d->platform = NULL;
}
