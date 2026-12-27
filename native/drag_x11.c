// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include "drag.h"
#include <stdlib.h>
#include <string.h>
#include <xcb/xcb.h>

// A separate X client owns XdndSelection. SDL keeps its normal event queue,
// including the release that ends its implicit pointer grab.
enum atom { AWARE, ENTER, LEAVE, POSITION, STATUS, DROP, FINISHED, COPY, SELECTION,
            TYPES, ACTIONS, TARGETS, URI, CUT, INCR, PROXY, SERVICE, PATH, ATOM_COUNT };
static const char *const names[] = {
    "XdndAware", "XdndEnter", "XdndLeave", "XdndPosition", "XdndStatus",
    "XdndDrop", "XdndFinished", "XdndActionCopy", "XdndSelection",
    "XdndTypeList", "XdndActionList", "TARGETS", URI_LIST, KDE_COPY, "INCR", "XdndProxy", KDE_SERVICE, KDE_PATH
};

struct x_source {
    xcb_connection_t *c;
    xcb_window_t root, source, own, target, receiver;
    xcb_atom_t atoms[ATOM_COUNT];
    uint32_t version, position, latest;
    bool waiting, accepted, released, dropped, pending, incremental;
    uint64_t sent_at, release_time, last_query;
    xcb_selection_request_event_t request;
    size_t offset, chunk;
};

static uint32_t property(struct x_source *s, xcb_window_t w, enum atom key)
{
    xcb_get_property_reply_t *reply = xcb_get_property_reply(s->c, xcb_get_property(
        s->c, 0, w, s->atoms[key], XCB_GET_PROPERTY_TYPE_ANY, 0, 1), NULL);
    uint32_t value = 0;
    if (reply && reply->format == 32 && xcb_get_property_value_length(reply) == 4)
        memcpy(&value, xcb_get_property_value(reply), sizeof value);
    free(reply);
    return value;
}

static void message(struct x_source *s, enum atom type,
                    uint32_t a, uint32_t b, uint32_t c, uint32_t e)
{
    xcb_client_message_event_t event = {
        .response_type = XCB_CLIENT_MESSAGE, .format = 32,
        .window = s->target, .type = s->atoms[type],
        .data.data32 = {s->source, a, b, c, e}
    };
    xcb_send_event(s->c, 0, s->receiver, XCB_EVENT_MASK_NO_EVENT, (char *)&event);
}

static void notify(struct x_source *s, xcb_selection_request_event_t *req, xcb_atom_t property);

static void leave_target(struct x_source *s)
{
    if (s->pending) {
        notify(s, &s->request, XCB_NONE);
        s->pending = false;
    }
    if (s->target && !s->dropped) message(s, LEAVE, 0, 0, 0, 0);
    s->target = XCB_NONE;
    s->accepted = s->waiting = false;
}

static void follow_pointer(struct drag *d, struct x_source *s, uint64_t now)
{
    xcb_window_t w = s->root;
    xcb_window_t target = XCB_NONE;
    uint32_t version = 0, position = 0;
    for (int depth = 0; w && depth < 32; ++depth) {
        xcb_query_pointer_reply_t *p = xcb_query_pointer_reply(s->c, xcb_query_pointer(s->c, w), NULL);
        if (!p) break;
        if (!depth) {
            position = ((uint32_t)(uint16_t)p->root_x << 16) | (uint16_t)p->root_y;
            s->released = !(p->mask & XCB_BUTTON_MASK_1);
            if (s->released) s->release_time = now;
        }
        xcb_window_t child = p->child;
        free(p);
        if (w == s->own) {
            d->result = DRAG_RETURNED;
            return;
        }
        if (w != s->root && (version = property(s, w, AWARE)) >= 3) {
            target = w;
            break;
        }
        w = child;
    }
    bool changed = s->target != target;
    if (changed) {
        leave_target(s);
        if (target) {
            s->target = s->receiver = target;
            xcb_window_t proxy = property(s, target, PROXY);
            if (proxy && property(s, proxy, PROXY) == proxy) s->receiver = proxy;
            s->version = version > 5 ? 5 : version;
            if (d->service) message(s, ENTER, s->version << 24, s->atoms[SERVICE], s->atoms[PATH], 0);
            else message(s, ENTER, s->version << 24, s->atoms[URI], s->atoms[CUT], 0);
        }
    }
    s->latest = position;
    if (changed) s->position = ~position;
}

// Xdnd permits one outstanding Position at a time. Some targets read the
// selection synchronously before acknowledging the first one. Coalesce
// intervening motion and check the actual release point before dropping.
static void update_position(struct x_source *s, uint64_t now)
{
    if (!s->target || s->dropped || s->waiting) return;
    if (s->position == s->latest && (s->released || now - s->sent_at <= 250)) return;
    message(s, POSITION, 0, s->latest, XCB_CURRENT_TIME, s->atoms[COPY]);
    s->position = s->latest;
    s->waiting = true;
    s->sent_at = now;
}

static void notify(struct x_source *s, xcb_selection_request_event_t *req, xcb_atom_t property)
{
    xcb_selection_notify_event_t answer = {
        .response_type = XCB_SELECTION_NOTIFY, .time = req->time,
        .requestor = req->requestor, .selection = req->selection,
        .target = req->target, .property = property
    };
    // XSendEvent always reads a complete 32-byte wire event.
    char buffer[32] = {0};
    memcpy(buffer, &answer, sizeof answer);
    xcb_send_event(s->c, 0, req->requestor, XCB_EVENT_MASK_NO_EVENT, buffer);
}

static void send_list(struct drag *d, struct x_source *s)
{
    xcb_selection_request_event_t *r = &s->request;
    s->pending = false;
    if (d->size <= s->chunk) {
        xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, r->requestor, r->property,
                            r->target, 8, d->size, d->uris);
        d->sent = true;
    } else {
        // ICCCM incremental selection transfer for large multi-selections.
        uint32_t size = (uint32_t)d->size;
        uint32_t mask = XCB_EVENT_MASK_PROPERTY_CHANGE;
        xcb_change_window_attributes(s->c, r->requestor, XCB_CW_EVENT_MASK, &mask);
        xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, r->requestor, r->property,
                            s->atoms[INCR], 32, 1, &size);
        s->offset = 0;
        s->incremental = true;
    }
    notify(s, r, r->property);
}

static void request_data(struct drag *d, struct x_source *s, xcb_selection_request_event_t *r)
{
    if (!r->property) r->property = r->target;
    if (r->selection != s->atoms[SELECTION] || !s->target) {
        notify(s, r, XCB_NONE);
        return;
    }
    if (r->target == s->atoms[TARGETS]) {
        uint32_t targets[] = {s->atoms[TARGETS], s->atoms[d->service ? SERVICE : URI], s->atoms[d->service ? PATH : CUT]};
        xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, r->requestor, r->property,
                            XCB_ATOM_ATOM, 32, 3, targets);
    } else if (d->service && (r->target == s->atoms[SERVICE] || r->target == s->atoms[PATH])) {
        const char *value = r->target == s->atoms[SERVICE] ? d->service : d->path;
        if (value == d->path) d->addressed = true;
        xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, r->requestor, r->property,
                            r->target, 8, strlen(value), value);
    } else if (r->target == s->atoms[CUT]) {
        xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, r->requestor, r->property, r->target, 8, 1, "0");
    } else if (r->target == s->atoms[URI] && !d->service && !s->incremental) {
        if (s->pending) notify(s, &s->request, XCB_NONE);
        s->request = *r;
        s->pending = true;
        d->requested = true;
        if (d->ready) send_list(d, s);
        return;
    } else {
        notify(s, r, XCB_NONE);
        return;
    }
    notify(s, r, r->property);
}

static void send_chunk(struct drag *d, struct x_source *s, xcb_property_notify_event_t *e)
{
    xcb_selection_request_event_t *r = &s->request;
    if (!s->incremental || e->state != XCB_PROPERTY_DELETE ||
        e->window != r->requestor || e->atom != r->property) return;
    size_t size = d->size - s->offset;
    if (size > s->chunk) size = s->chunk;
    xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, r->requestor, r->property,
                        r->target, 8, size, d->uris + s->offset);
    s->offset += size;
    if (!size) {
        d->sent = true;
        s->incremental = false;
    }
}

void x_step(struct drag *d)
{
    struct x_source *s = d->platform;
    uint64_t now = SDL_GetTicks();
    if (xcb_connection_has_error(s->c)) {
        d->result = DRAG_ERROR;
        return;
    }
    for (xcb_generic_event_t *e; (e = xcb_poll_for_event(s->c)); free(e)) {
        switch (e->response_type & 127) {
        case XCB_SELECTION_REQUEST: request_data(d, s, (void *)e); break;
        case XCB_PROPERTY_NOTIFY: send_chunk(d, s, (void *)e); break;
        case XCB_SELECTION_CLEAR: d->result = DRAG_CANCELLED; break;
        case XCB_CLIENT_MESSAGE: {
            xcb_client_message_event_t *m = (void *)e;
            if (m->format != 32 || m->data.data32[0] != s->target || m->window != s->source) break;
            if (m->type == s->atoms[STATUS]) {
                s->waiting = false;
                s->accepted = (m->data.data32[1] & 1) && m->data.data32[4] == s->atoms[COPY];
            } else if (m->type == s->atoms[FINISHED] && s->dropped) {
                d->result = d->sent && (s->version < 5 || (m->data.data32[1] & 1)) ? DRAG_DONE : DRAG_CANCELLED;
            }
            break;
        }
        }
    }
    if (d->result != DRAG_ACTIVE) return;
    if (!s->released && now - s->last_query >= 10) {
        follow_pointer(d, s, now);
        s->last_query = now;
    }
    if (d->result != DRAG_ACTIVE) return;
    if (s->pending && d->ready) send_list(d, s);
    update_position(s, now);
    if (s->released && !s->dropped && !s->waiting) {
        if (!s->target || !s->accepted) d->result = DRAG_CANCELLED;
        else {
            message(s, DROP, 0, XCB_CURRENT_TIME, 0, 0);
            s->dropped = true;
            d->dropped = now;
        }
    }
    if (s->released && now - s->release_time > 30000) d->result = DRAG_ERROR;
    xcb_flush(s->c);
}

bool x_start(struct drag *d)
{
    struct x_source *s = d->platform = calloc(1, sizeof *s);
    if (!s) return false;
    s->own = (xcb_window_t)SDL_GetNumberProperty(SDL_GetWindowProperties(d->window), SDL_PROP_WINDOW_X11_WINDOW_NUMBER, 0);
    int index = 0;
    s->c = xcb_connect(NULL, &index);
    if (!s->own || !s->c || xcb_connection_has_error(s->c)) return false;
    xcb_screen_iterator_t screens = xcb_setup_roots_iterator(xcb_get_setup(s->c));
    while (index-- > 0 && screens.rem) xcb_screen_next(&screens);
    if (!screens.rem) return false;
    s->root = screens.data->root;
    s->source = xcb_generate_id(s->c);
    xcb_create_window(s->c, XCB_COPY_FROM_PARENT, s->source, s->root, 0, 0, 1, 1, 0,
                      XCB_WINDOW_CLASS_INPUT_OUTPUT, XCB_COPY_FROM_PARENT, 0, NULL);
    xcb_intern_atom_cookie_t cookies[ATOM_COUNT];
    for (int i = 0; i < ATOM_COUNT; ++i)
        cookies[i] = xcb_intern_atom(s->c, 0, strlen(names[i]), names[i]);
    for (int i = 0; i < ATOM_COUNT; ++i) {
        xcb_intern_atom_reply_t *r = xcb_intern_atom_reply(s->c, cookies[i], NULL);
        if (!r) return false;
        s->atoms[i] = r->atom;
        free(r);
    }
    s->chunk = xcb_get_maximum_request_length(s->c) * 4u - 256;
    if (s->chunk > 128 * 1024) s->chunk = 128 * 1024;
    uint32_t types[] = {s->atoms[d->service ? SERVICE : URI], s->atoms[d->service ? PATH : CUT]};
    xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, s->source, s->atoms[TYPES], XCB_ATOM_ATOM, 32, 2, types);
    xcb_change_property(s->c, XCB_PROP_MODE_REPLACE, s->source, s->atoms[ACTIONS], XCB_ATOM_ATOM, 32, 1, &s->atoms[COPY]);
    xcb_set_selection_owner(s->c, s->source, s->atoms[SELECTION], XCB_CURRENT_TIME);
    xcb_flush(s->c);
    return true;
}

void x_stop(struct drag *d)
{
    struct x_source *s = d->platform;
    if (!s) return;
    if (s->c) {
        leave_target(s);
        xcb_flush(s->c);
        xcb_disconnect(s->c);
    }
    free(s);
    d->platform = NULL;
}
