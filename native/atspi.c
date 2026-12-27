// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <SDL3/SDL.h>
#include <errno.h>
#include <stddef.h>
#include <string.h>
#include <sys/eventfd.h>
#include <systemd/sd-bus.h>
#include <systemd/sd-event.h>
#include <unistd.h>

// Read-only AT-SPI tree: application -> frame -> focused Sol panel. Blood
// supplies only the public summary, never text buffers, logs or credentials.
#define SPI "org.a11y.atspi."
#define ROOT "/org/a11y/atspi/accessible/root"
#define FRAME "/org/a11y/atspi/accessible/window"
#define PANEL "/org/a11y/atspi/accessible/panel"
#define REGISTRY SPI "Registry"
#define ACCESSIBLE SPI "Accessible"
#define APPLICATION SPI "Application"
#define OBJECT SPI "Event.Object"
#define CACHE_ITEM "((so)(so)(so)iiassusau)"
#define METHOD(name, in, out) SD_BUS_METHOD(name, in, out, query, SD_BUS_VTABLE_UNPRIVILEGED)
#define PROP(name, type) SD_BUS_PROPERTY(name, type, property, 0, 0)

struct bridge {
    SDL_Thread *worker;
    SDL_Mutex *lock;
    int wake;
    bool stop, pending_showing;
    char label[512]; // focused control caption for this frame, SDL thread only
    char pending[1024];
    // Only the worker touches the bus or any fields below.
    sd_event *loop;
    sd_bus *session, *bus;
    const char *name;
    char registry[256], current[1024];
    bool showing;
    int32_t id;
};

enum node { APP, WINDOW, VIEW };
static const char *roles[] = { "application", "frame", "panel" };
static const uint32_t role_ids[] = { 75, 23, 39 }; // AtspiRole

static enum node node_at(const char *path)
{
    return !strcmp(path, ROOT) ? APP : !strcmp(path, FRAME) ? WINDOW : VIEW;
}

static uint32_t states(struct bridge *b, enum node node)
{
    // AtspiStateType bits: enabled, sensitive, visible. A minimized
    // window remains visible in the hierarchy but is no longer showing.
    uint32_t bits = (1u<<8) | (1u<<24) | (1u<<30);
    if (node == APP || b->showing) bits |= 1u<<25;
    if (node == VIEW) bits |= 1u<<11; // focusable
    if (b->current[0]) bits |= node == VIEW ? 1u<<12 : 1u<<1; // focused or active
    return bits;
}

static int property(sd_bus *bus, const char *path, const char *iface, const char *key,
                    sd_bus_message *reply, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    enum node node = node_at(path);
    if (!strcmp(key, "Name"))
        return sd_bus_message_append(reply, "s", node == VIEW ? b->current : "MiFTP");
    if (!strcmp(key, "ChildCount")) return sd_bus_message_append(reply, "i", node != VIEW);
    if (!strcmp(key, "Parent"))
        return sd_bus_message_append(reply, "(so)", node == APP ? b->registry : b->name, node == VIEW ? FRAME : ROOT);
    if (!strcmp(key, "ToolkitName")) return sd_bus_message_append(reply, "s", "SDL");
    if (!strcmp(key, "Version")) return sd_bus_message_append(reply, "s", "3");
    return sd_bus_message_append(reply, "s", "");
}

static int query(sd_bus_message *m, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    const char *key = sd_bus_message_get_member(m);
    enum node node = node_at(sd_bus_message_get_path(m));
    bool root = node == APP, panel = node == VIEW;
    if (!strcmp(key, "GetRole")) return sd_bus_reply_method_return(m, "u", role_ids[node]);
    if (!strcmp(key, "GetRoleName") || !strcmp(key, "GetLocalizedRoleName"))
        return sd_bus_reply_method_return(m, "s", roles[node]);
    if (!strcmp(key, "GetState")) return sd_bus_reply_method_return(m, "au", 2u, states(b, node), 0u);
    if (!strcmp(key, "GetApplication")) return sd_bus_reply_method_return(m, "(so)", b->name, ROOT);
    if (!strcmp(key, "GetInterfaces"))
        return sd_bus_reply_method_return(m, "as", root ? 2u : 1u, ACCESSIBLE, APPLICATION);
    if (!strcmp(key, "GetIndexInParent")) return sd_bus_reply_method_return(m, "i", root ? -1 : 0);
    if (!strcmp(key, "GetChildAtIndex")) {
        int32_t index;
        if (panel || sd_bus_message_read(m, "i", &index) <= 0 || index)
            return sd_bus_reply_method_return(m, "(so)", "", "/org/a11y/atspi/null");
        return sd_bus_reply_method_return(m, "(so)", b->name, root ? FRAME : PANEL);
    }
    if (!strcmp(key, "GetChildren"))
        return sd_bus_reply_method_return(m, "a(so)", panel ? 0u : 1u, b->name, root ? FRAME : PANEL);
    if (!strcmp(key, "GetAttributes")) return sd_bus_reply_method_return(m, "a{ss}", 0u);
    return sd_bus_reply_method_return(m, "a(ua(so))", 0u);
}

// libatspi requests the initial tree in one call, then tracks name and
// focus changes through the events below.
static int items(sd_bus_message *m, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    const char *app = b->name;
    return sd_bus_reply_method_return(m, "a" CACHE_ITEM, 3u,
        app, ROOT, app, ROOT, b->registry, ROOT, -1, 1,
        2u, ACCESSIBLE, APPLICATION, "MiFTP", role_ids[APP], "", 2u, states(b, APP), 0u,
        app, FRAME, app, ROOT, app, ROOT, 0, 1,
        1u, ACCESSIBLE, "MiFTP", role_ids[WINDOW], "", 2u, states(b, WINDOW), 0u,
        app, PANEL, app, ROOT, app, FRAME, 0, 0,
        1u, ACCESSIBLE, b->current, role_ids[VIEW], "", 2u, states(b, VIEW), 0u);
}

static const sd_bus_vtable cache[] = {
    SD_BUS_VTABLE_START(0),
    SD_BUS_METHOD("GetItems", "", "a" CACHE_ITEM, items, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_VTABLE_END
};

static const sd_bus_vtable accessible[] = {
    SD_BUS_VTABLE_START(0),
    PROP("Name", "s"), PROP("Description", "s"), PROP("Parent", "(so)"),
    PROP("ChildCount", "i"), PROP("AccessibleId", "s"), PROP("Locale", "s"),
    METHOD("GetRole", "", "u"), METHOD("GetRoleName", "", "s"),
    METHOD("GetLocalizedRoleName", "", "s"), METHOD("GetState", "", "au"),
    METHOD("GetApplication", "", "(so)"), METHOD("GetInterfaces", "", "as"),
    METHOD("GetIndexInParent", "", "i"), METHOD("GetChildAtIndex", "i", "(so)"),
    METHOD("GetChildren", "", "a(so)"), METHOD("GetAttributes", "", "a{ss}"),
    METHOD("GetRelationSet", "", "a(ua(so))"),
    SD_BUS_VTABLE_END
};

static const sd_bus_vtable application[] = {
    SD_BUS_VTABLE_START(0),
    PROP("ToolkitName", "s"), PROP("Version", "s"),
    SD_BUS_WRITABLE_PROPERTY("Id", "i", NULL, NULL, offsetof(struct bridge, id), SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_VTABLE_END
};

static void publish(struct bridge *b)
{
    char text[sizeof b->pending];
    SDL_LockMutex(b->lock);
    bool stop = b->stop, showing = b->pending_showing;
    SDL_strlcpy(text, b->pending, sizeof text);
    SDL_UnlockMutex(b->lock);
    if (stop) { sd_event_exit(b->loop, 0); return; }
    if (!b->registry[0]) return;
    if (showing != b->showing) {
        b->showing = showing;
        sd_bus_emit_signal(b->bus, FRAME, OBJECT, "StateChanged", "siiva{sv}",
                           "showing", showing, 0, "i", 0, 0u);
        sd_bus_emit_signal(b->bus, PANEL, OBJECT, "StateChanged", "siiva{sv}",
                           "showing", showing, 0, "i", 0, 0u);
    }
    if (!strcmp(text, b->current)) return;
    bool active = text[0] != 0, changed = active != (b->current[0] != 0);
    SDL_strlcpy(b->current, text, sizeof b->current);
    sd_bus_emit_signal(b->bus, PANEL, OBJECT, "PropertyChange", "siiva{sv}",
                       "accessible-name", 0, 0, "s", text, 0u);
    if (changed) {
        sd_bus_emit_signal(b->bus, FRAME, SPI "Event.Window", active ? "Activate" : "Deactivate",
                           "siiva{sv}", "", 0, 0, "s", "MiFTP", 0u);
        sd_bus_emit_signal(b->bus, FRAME, OBJECT, "StateChanged", "siiva{sv}",
                           "active", active, 0, "i", 0, 0u);
        sd_bus_emit_signal(b->bus, PANEL, OBJECT, "StateChanged", "siiva{sv}",
                           "focused", active, 0, "i", 0, 0u);
    }
    if (active)
        sd_bus_emit_signal(b->bus, PANEL, OBJECT, "Announcement", "siiva{sv}",
                           "", 1, 0, "s", text, 0u); // ATSPI_LIVE_POLITE
}

static int update(sd_event_source *source, int fd, uint32_t events, void *data)
{
    eventfd_t count;
    if (eventfd_read(fd, &count) == 0) publish(data);
    return 0;
}

static int embedded(sd_bus_message *reply, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    const char *registry, *root;
    if (sd_bus_message_read(reply, "(so)", &registry, &root) <= 0)
        return sd_event_exit(b->loop, 0);
    SDL_strlcpy(b->registry, registry, sizeof b->registry);
    publish(b);
    return 0;
}

static bool connect_bus(struct bridge *b, const char *address)
{
    if (strncmp(address, "unix:", 5) || strchr(address, ';')) return false;
    return sd_bus_new(&b->bus) >= 0 && sd_bus_set_address(b->bus, address) >= 0 &&
        sd_bus_set_bus_client(b->bus, 1) >= 0 && sd_bus_start(b->bus) >= 0 &&
        sd_bus_attach_event(b->bus, b->loop, 0) >= 0 &&
        sd_bus_add_object_vtable(b->bus, NULL, ROOT, ACCESSIBLE, accessible, b) >= 0 &&
        sd_bus_add_object_vtable(b->bus, NULL, FRAME, ACCESSIBLE, accessible, b) >= 0 &&
        sd_bus_add_object_vtable(b->bus, NULL, PANEL, ACCESSIBLE, accessible, b) >= 0 &&
        sd_bus_add_object_vtable(b->bus, NULL, "/org/a11y/atspi/cache", SPI "Cache", cache, b) >= 0 &&
        sd_bus_add_object_vtable(b->bus, NULL, ROOT, APPLICATION, application, b) >= 0;
}

static int address_ready(sd_bus_message *reply, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    const char *address;
    if (sd_bus_message_read(reply, "s", &address) <= 0 || !connect_bus(b, address))
        return sd_event_exit(b->loop, 0);
    return 0;
}

// Handle D-Bus activation and AT queries off the SDL event loop. All calls
// are asynchronous so an absent or stalled service cannot delay shutdown.
static int serve(void *data)
{
    struct bridge *b = data;
    const char *direct = SDL_getenv("AT_SPI_BUS_ADDRESS");
    if (sd_event_new(&b->loop) < 0 ||
        sd_event_add_io(b->loop, NULL, b->wake, EPOLLIN, update, b) < 0) goto out;
    if (direct && *direct) {
        if (!connect_bus(b, direct)) goto out;
    } else if (sd_bus_open_user(&b->session) < 0 ||
               sd_bus_attach_event(b->session, b->loop, 0) < 0 ||
               sd_bus_call_method_async(b->session, NULL, "org.a11y.Bus", "/org/a11y/bus",
                                        "org.a11y.Bus", "GetAddress", address_ready, b, "") < 0) goto out;
    while (sd_event_run(b->loop, UINT64_MAX) > 0) {
        if (b->bus && !b->name && sd_bus_is_ready(b->bus) > 0) {
            if (sd_bus_get_unique_name(b->bus, &b->name) < 0 ||
                sd_bus_call_method_async(b->bus, NULL, REGISTRY, ROOT, SPI "Socket", "Embed",
                                         embedded, b, "(so)", b->name, ROOT) < 0) break;
        }
    }
out:
    sd_bus_close_unref(b->session);
    sd_bus_close_unref(b->bus);
    sd_event_unref(b->loop);
    return 0;
}

static void wake(struct bridge *b)
{
    while (eventfd_write(b->wake, 1) < 0 && errno == EINTR) {}
}

void miftp_atspi_label(struct bridge *b, const char *label)
{
    SDL_utf8strlcpy(b->label, label, sizeof b->label);
}

void miftp_atspi_set(struct bridge *b, const char *summary, bool showing)
{
    char text[sizeof b->pending];
    size_t n = SDL_utf8strlcpy(text, summary, sizeof text);
    if (n && b->label[0] && n + 3 < sizeof text) {
        text[n++] = '.';
        text[n++] = ' ';
        SDL_utf8strlcpy(text + n, b->label, sizeof text - n);
    }
    b->label[0] = 0;
    SDL_LockMutex(b->lock);
    bool changed = b->pending_showing != showing || strcmp(text, b->pending) != 0;
    b->pending_showing = showing;
    if (changed) SDL_strlcpy(b->pending, text, sizeof b->pending);
    SDL_UnlockMutex(b->lock);
    if (changed) wake(b);
}

void miftp_atspi_close(struct bridge *b)
{
    if (!b) return;
    if (b->worker) {
        SDL_LockMutex(b->lock);
        b->stop = true;
        SDL_UnlockMutex(b->lock);
        wake(b);
        SDL_WaitThread(b->worker, NULL);
    }
    if (b->wake >= 0) close(b->wake);
    SDL_DestroyMutex(b->lock);
    SDL_free(b);
}

struct bridge *miftp_atspi_open(void)
{
    struct bridge *b = SDL_calloc(1, sizeof *b);
    if (!b) return NULL;
    b->wake = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
    b->lock = SDL_CreateMutex();
    if (b->wake >= 0 && b->lock) b->worker = SDL_CreateThread(serve, "MiFTP AT-SPI", b);
    if (b->worker) return b;
    miftp_atspi_close(b);
    return NULL;
}
