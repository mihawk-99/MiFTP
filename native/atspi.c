// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <SDL3/SDL.h>
#include <errno.h>
#include <stddef.h>
#include <string.h>
#include <sys/eventfd.h>
#include <time.h>
#include <systemd/sd-bus.h>
#include <systemd/sd-event.h>
#include <unistd.h>

// Sol owns the keyboard focus. Keep its panel as the only announcement
// source. A fixed tree exposes the current public controls and one caret
// per list, without copying directories, queue histories or field values.
#define SPI "org.a11y.atspi."
#define BASE "/org/a11y/atspi/accessible/"
#define ROOT BASE "root"
#define FRAME BASE "window"
#define PANEL BASE "panel"
#define REGISTRY SPI "Registry"
#define ACCESSIBLE SPI "Accessible"
#define APPLICATION SPI "Application"
#define ACTION SPI "Action"
#define OBJECT SPI "Event.Object"
#define CACHE_ITEM "((so)(so)(so)iiassusau)"
#define METHOD(name, in, out) SD_BUS_METHOD(name, in, out, query, SD_BUS_VTABLE_UNPRIVILEGED)
#define PROP(name, type) SD_BUS_PROPERTY(name, type, property, 0, 0)

// Protocol AtspiRole values, without a build or runtime libatspi dependency.
enum role {
    CHECK_BOX = 7, DIALOG = 16, DIRECTORY = 17, FRAME_ROLE = 23, LIST = 31, ITEM = 32,
    MENU = 33, MENU_ENTRY = 35,
    TAB = 37, TABS = 38, PANEL_ROLE = 39, PASSWORD = 40, BUTTON = 43, TOOLBAR = 63,
    APP_ROLE = 75, ENTRY = 79
};
enum language { ENGLISH, FRENCH, SPANISH };
static const char *const locales[] = {"en", "fr", "es"};
static const char *const roles[][3] = {
    [APP_ROLE] = {"application", "application", "aplicación"}, [FRAME_ROLE] = {"frame", "cadre", "marco"},
    [PANEL_ROLE] = {"panel", "panneau", "panel"}, [TOOLBAR] = {"tool bar", "barre d’outils", "barra de herramientas"},
    [ENTRY] = {"entry", "zone de saisie", "campo de texto"}, [PASSWORD] = {"password text", "mot de passe", "contraseña"},
    [BUTTON] = {"push button", "bouton", "botón"}, [DIRECTORY] = {"directory pane", "volet de dossier", "panel de carpetas"},
    [LIST] = {"list", "liste", "lista"}, [ITEM] = {"list item", "élément de liste", "elemento de lista"},
    [TABS] = {"page tab list", "liste d’onglets", "lista de pestañas"}, [TAB] = {"page tab", "onglet", "pestaña"},
    [MENU] = {"menu", "menu", "menú"}, [MENU_ENTRY] = {"menu item", "élément de menu", "elemento de menú"},
    [CHECK_BOX] = {"check box", "case à cocher", "casilla"}, [DIALOG] = {"dialog", "boîte de dialogue", "diálogo"}
};

// Stable object paths also identify controls to Blood. Queries and the
// initial libatspi cache use exactly this same topology and child order.
enum node {
    APP, WINDOW, VIEW, QUICK, LOCAL, REMOTE, QUEUE, LOCAL_PATH, LOCAL_FILES,
    REMOTE_PATH, REMOTE_FILES, QUEUE_TABS, QUEUE_FILES, QUEUE_ITEM,
    MENU_NODE, DIALOG_NODE, MENU_ITEM, DIALOG_BUTTON, DIALOG_INPUT, DIALOG_PASSWORD,
    DIALOG_CHECK, HOST, USER, SECRET, PORT, CONNECT, SITES, PROTOCOL, LOCAL_ITEM,
    REMOTE_ITEM, WAITING, FAILED, SUCCESSFUL, QUEUE_SEARCH
};
static const struct { const char *path; enum node parent; enum role role; } nodes[] = {
    [APP] = {ROOT, APP, APP_ROLE},
    [WINDOW] = {FRAME, APP, FRAME_ROLE},
    [VIEW] = {PANEL, WINDOW, PANEL_ROLE},
    [QUICK] = {BASE "quick", VIEW, TOOLBAR},
    [LOCAL] = {BASE "local", VIEW, DIRECTORY},
    [REMOTE] = {BASE "remote", VIEW, DIRECTORY},
    [QUEUE] = {BASE "queue", VIEW, PANEL_ROLE},
    [LOCAL_PATH] = {BASE "local_path", LOCAL, ENTRY},
    [LOCAL_FILES] = {BASE "local_files", LOCAL, LIST},
    [REMOTE_PATH] = {BASE "remote_path", REMOTE, ENTRY},
    [REMOTE_FILES] = {BASE "remote_files", REMOTE, LIST},
    [QUEUE_TABS] = {BASE "queue_tabs", QUEUE, TABS},
    [QUEUE_FILES] = {BASE "queue_files", QUEUE, LIST},
    [QUEUE_ITEM] = {BASE "queue_item", QUEUE_FILES, ITEM},
    [MENU_NODE] = {BASE "menu", VIEW, MENU},
    [DIALOG_NODE] = {BASE "dialog", VIEW, DIALOG},
    [MENU_ITEM] = {BASE "menu_item", MENU_NODE, MENU_ENTRY},
    [DIALOG_BUTTON] = {BASE "dialog_button", DIALOG_NODE, BUTTON},
    [DIALOG_INPUT] = {BASE "dialog_input", DIALOG_NODE, ENTRY},
    [DIALOG_PASSWORD] = {BASE "dialog_password", DIALOG_NODE, PASSWORD},
    [DIALOG_CHECK] = {BASE "dialog_check", DIALOG_NODE, CHECK_BOX},
    [HOST] = {BASE "host", QUICK, ENTRY},
    [USER] = {BASE "user", QUICK, ENTRY},
    [SECRET] = {BASE "password", QUICK, PASSWORD},
    [PORT] = {BASE "port", QUICK, ENTRY},
    [CONNECT] = {BASE "connect", QUICK, BUTTON},
    [SITES] = {BASE "sites", QUICK, BUTTON},
    [PROTOCOL] = {BASE "protocol", QUICK, BUTTON},
    [LOCAL_ITEM] = {BASE "local_item", LOCAL_FILES, ITEM},
    [REMOTE_ITEM] = {BASE "remote_item", REMOTE_FILES, ITEM},
    [WAITING] = {BASE "waiting", QUEUE_TABS, TAB},
    [FAILED] = {BASE "failed", QUEUE_TABS, TAB},
    [SUCCESSFUL] = {BASE "successful", QUEUE_TABS, TAB},
    [QUEUE_SEARCH] = {BASE "queue_search", QUEUE, ENTRY},
};
#define COUNT SDL_arraysize(nodes)

struct control {
    char name[512];
    bool enabled, selected;
};

struct snapshot {
    char summary[1024];
    struct control controls[COUNT];
    enum node active;
    bool showing;
    enum language language;
};

struct bridge {
    SDL_Thread *worker;
    SDL_Mutex *lock;
    int wake;
    bool stop;
    // Only the SDL thread can perform a focus change. The lock protects
    // this single request slot and the public snapshot, never a bus call.
    enum node requested;
    bool claimed, complete, accepted;
    char label[512]; // extra caption for this frame, SDL thread only
    struct snapshot staging, pending;
    // Only the worker touches the bus or any fields below.
    sd_event *loop;
    sd_bus *session, *bus;
    const char *name;
    char registry[256];
    struct snapshot current;
    int32_t id;
    sd_bus_message *action;
    sd_event_source *deadline;
};

static enum node node_at(const char *path)
{
    // Only registered object paths enter the property and method handlers.
    for (size_t i = APP; i < COUNT; ++i)
        if (!strcmp(nodes[i].path, path)) return i;
    return APP;
}

static const char *identifier(enum node node)
{
    return nodes[node].path + sizeof BASE - 1;
}

// Read-only navigation. Never expose a value, an arbitrary keystroke,
// a connection button, file action, password field or modal control.
static bool navigable(enum node n)
{
    return n == HOST || n == USER || n == PORT || n == LOCAL_PATH || n == REMOTE_PATH ||
        n == LOCAL_FILES || n == REMOTE_FILES || n == QUEUE_FILES || n == QUEUE_SEARCH ||
        n == WAITING || n == FAILED || n == SUCCESSFUL;
}

static bool available(const struct snapshot *s, enum node n)
{
    const struct control *c = &s->controls[n];
    return s->showing && s->summary[0] && c->name[0] && c->enabled;
}

static int child_count(enum node node)
{
    int count = 0;
    for (size_t i = WINDOW; i < COUNT; ++i) count += nodes[i].parent == node;
    return count;
}

static int index_in_parent(enum node node)
{
    if (node == APP) return -1;
    int index = 0;
    for (size_t i = WINDOW; i < node; ++i) index += nodes[i].parent == nodes[node].parent;
    return index;
}

static const char *name_of(const struct snapshot *s, enum node node)
{
    if (node == APP || node == WINDOW) return "MiFTP";
    return node == VIEW ? s->summary : s->controls[node].name;
}

// AtspiStateType bits. Every change is reflected in the worker's events.
enum state {
    ACTIVE = 1u<<1, CHECKED = 1u<<4, ENABLED = 1u<<8, FOCUSABLE = 1u<<11, FOCUSED = 1u<<12,
    MODAL = 1u<<16, MULTISELECTABLE = 1u<<18, SELECTABLE = 1u<<22, SELECTED = 1u<<23,
    SENSITIVE = 1u<<24, SHOWING = 1u<<25, VISIBLE = 1u<<30
};

static uint32_t states(const struct snapshot *s, enum node node)
{
    if (node <= VIEW) {
        uint32_t bits = ENABLED | SENSITIVE | VISIBLE;
        if (node == APP || s->showing) bits |= SHOWING;
        if (node == VIEW) bits |= FOCUSABLE;
        if (s->summary[0]) bits |= node == VIEW ? FOCUSED : ACTIVE;
        return bits;
    }
    const struct control *c = &s->controls[node];
    if (!c->name[0]) return 0;
    uint32_t bits = VISIBLE | SHOWING;
    if (c->enabled) bits |= ENABLED | SENSITIVE;
    if (navigable(node)) bits |= FOCUSABLE;
    if (nodes[node].role == DIALOG) bits |= MODAL;
    if (nodes[node].role == CHECK_BOX && c->selected) bits |= CHECKED;
    if (nodes[node].role == LIST) bits |= MULTISELECTABLE;
    // A newly attached reader may have missed the last descendant event.
    // Identify the active list even if its caret is on an unselected row.
    if ((nodes[node].role == LIST || nodes[node].role == TABS) && nodes[s->active].parent == node)
        bits |= ACTIVE;
    if (nodes[node].role == TAB || nodes[node].role == ITEM) {
        bits |= SELECTABLE;
        if (c->selected) bits |= SELECTED;
    } else if (s->active == node) bits |= ACTIVE;
    return bits;
}

static int property(sd_bus *bus, const char *path, const char *iface, const char *key,
                    sd_bus_message *reply, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    enum node node = node_at(path);
    if (!strcmp(key, "NActions")) return sd_bus_message_append(reply, "i", 1);
    if (!strcmp(key, "version")) return sd_bus_message_append(reply, "u", 1u);
    if (!strcmp(key, "Name")) return sd_bus_message_append(reply, "s", name_of(&b->current, node));
    if (!strcmp(key, "ChildCount")) return sd_bus_message_append(reply, "i", child_count(node));
    if (!strcmp(key, "Parent"))
        return sd_bus_message_append(reply, "(so)", node == APP ? b->registry : b->name, nodes[nodes[node].parent].path);
    if (!strcmp(key, "AccessibleId")) return sd_bus_message_append(reply, "s", identifier(node));
    if (!strcmp(key, "Locale")) return sd_bus_message_append(reply, "s", locales[b->current.language]);
    if (!strcmp(key, "ToolkitName")) return sd_bus_message_append(reply, "s", "SDL");
    if (!strcmp(key, "Version")) return sd_bus_message_append(reply, "s", "3");
    return sd_bus_message_append(reply, "s", "");
}

static int array_reply(sd_bus_message *m, struct bridge *b, enum node parent, bool cache)
{
    sd_bus_message *reply = NULL;
    int rc = sd_bus_message_new_method_return(m, &reply);
    if (rc >= 0) rc = sd_bus_message_open_container(reply, 'a', cache ? CACHE_ITEM : "(so)");
    for (size_t i = APP; rc >= 0 && i < COUNT; ++i) {
        if (!cache) {
            if (i != APP && nodes[i].parent == parent)
                rc = sd_bus_message_append(reply, "(so)", b->name, nodes[i].path);
            continue;
        }
        if (i == APP) {
            rc = sd_bus_message_append(reply, CACHE_ITEM, b->name, ROOT, b->name, ROOT,
                b->registry, ROOT, -1, child_count(APP), 2u, ACCESSIBLE, APPLICATION,
                name_of(&b->current, APP), nodes[APP].role, "", 2u, states(&b->current, APP), 0u);
        } else if (navigable(i)) {
            rc = sd_bus_message_append(reply, CACHE_ITEM, b->name, nodes[i].path, b->name, ROOT,
                b->name, nodes[nodes[i].parent].path, index_in_parent(i), child_count(i), 2u, ACCESSIBLE, ACTION,
                name_of(&b->current, i), nodes[i].role, "", 2u, states(&b->current, i), 0u);
        } else {
            rc = sd_bus_message_append(reply, CACHE_ITEM, b->name, nodes[i].path, b->name, ROOT,
                b->name, nodes[nodes[i].parent].path, index_in_parent(i), child_count(i), 1u, ACCESSIBLE,
                name_of(&b->current, i), nodes[i].role, "", 2u, states(&b->current, i), 0u);
        }
    }
    if (rc >= 0) rc = sd_bus_message_close_container(reply);
    if (rc >= 0) rc = sd_bus_send(b->bus, reply, NULL);
    sd_bus_message_unref(reply);
    return rc;
}

static int query(sd_bus_message *m, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    const char *key = sd_bus_message_get_member(m);
    enum node node = node_at(sd_bus_message_get_path(m));
    enum role role = nodes[node].role;
    if (!strcmp(key, "GetRole")) return sd_bus_reply_method_return(m, "u", role);
    if (!strcmp(key, "GetRoleName")) return sd_bus_reply_method_return(m, "s", roles[role][ENGLISH]);
    if (!strcmp(key, "GetLocalizedRoleName"))
        return sd_bus_reply_method_return(m, "s", roles[role][b->current.language]);
    if (!strcmp(key, "GetState")) return sd_bus_reply_method_return(m, "au", 2u, states(&b->current, node), 0u);
    if (!strcmp(key, "GetApplication")) return sd_bus_reply_method_return(m, "(so)", b->name, ROOT);
    if (!strcmp(key, "GetInterfaces")) {
        if (navigable(node)) return sd_bus_reply_method_return(m, "as", 2u, ACCESSIBLE, ACTION);
        return sd_bus_reply_method_return(m, "as", node == APP ? 2u : 1u, ACCESSIBLE, APPLICATION);
    }
    if (!strcmp(key, "GetIndexInParent")) return sd_bus_reply_method_return(m, "i", index_in_parent(node));
    if (!strcmp(key, "GetChildAtIndex")) {
        int32_t index;
        if (sd_bus_message_read(m, "i", &index) > 0 && index >= 0) {
            for (size_t i = WINDOW; i < COUNT; ++i)
                if (nodes[i].parent == node && index-- == 0)
                    return sd_bus_reply_method_return(m, "(so)", b->name, nodes[i].path);
        }
        return sd_bus_reply_method_return(m, "(so)", "", "/org/a11y/atspi/null");
    }
    if (!strcmp(key, "GetChildren")) return array_reply(m, b, node, false);
    if (!strcmp(key, "GetAttributes")) return sd_bus_reply_method_return(m, "a{ss}", 0u);
    return sd_bus_reply_method_return(m, "a(ua(so))", 0u);
}

static int items(sd_bus_message *m, void *data, sd_bus_error *error)
{
    return array_reply(m, data, APP, true);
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

// Request only a known, visible navigation target. D-Bus replies belong
// to this worker. SDL never blocks on D-Bus and the worker never calls Blood.
static void finish_action(struct bridge *b, bool expire)
{
    if (!b->action) return;
    SDL_LockMutex(b->lock);
    bool done = b->complete || (expire && !b->claimed) || b->stop;
    bool accepted = b->complete && b->accepted;
    if (done) b->requested = APP;
    SDL_UnlockMutex(b->lock);
    if (!done) return;
    sd_bus_reply_method_return(b->action, "b", accepted);
    b->action = sd_bus_message_unref(b->action);
    b->deadline = sd_event_source_unref(b->deadline);
}

static int expire_action(sd_event_source *source, uint64_t usec, void *data)
{
    finish_action(data, true);
    return 0;
}

static int request_action(struct bridge *b, enum node node, sd_bus_message *m)
{
    if (b->action || !navigable(node) || !available(&b->current, node))
        return sd_bus_reply_method_return(m, "b", false);
    if (sd_event_add_time_relative(b->loop, &b->deadline, CLOCK_MONOTONIC, 1000000, 10000,
                                   expire_action, b) < 0)
        return sd_bus_reply_method_return(m, "b", false);
    SDL_LockMutex(b->lock);
    bool ready = !b->stop && available(&b->pending, node);
    if (ready) {
        b->requested = node;
        b->claimed = b->complete = b->accepted = false;
    }
    SDL_UnlockMutex(b->lock);
    if (!ready) {
        b->deadline = sd_event_source_unref(b->deadline);
        return sd_bus_reply_method_return(m, "b", false);
    }
    b->action = sd_bus_message_ref(m);
    // Wake the idle event loop. An event on its own carries no authority.
    SDL_Event event = { .type = SDL_EVENT_USER };
    SDL_PushEvent(&event);
    return 1;
}

static int action(sd_bus_message *m, void *data, sd_bus_error *error)
{
    struct bridge *b = data;
    enum node node = node_at(sd_bus_message_get_path(m));
    const char *key = sd_bus_message_get_member(m);
    enum language lang = b->current.language;
    static const char *const focus[] = {"focus", "placer le focus", "enfocar"};
    static const char *const select_tab[] = {"select", "sélectionner", "seleccionar"};
    static const char *const focus_text[] = {
        "Move keyboard focus here", "Placer le focus clavier ici", "Mover aquí el foco del teclado"
    };
    static const char *const tab_text[] = {
        "Show this transfer list", "Afficher cette liste de transferts", "Mostrar esta lista de transferencias"
    };
    bool tab = nodes[node].role == TAB;
    const char *const *name = tab ? select_tab : focus;
    const char *description = tab ? tab_text[lang] : focus_text[lang];
    if (!strcmp(key, "GetActions"))
        return sd_bus_reply_method_return(m, "a(sss)", 1u, name[lang], description, "");
    int32_t index;
    bool valid = sd_bus_message_read(m, "i", &index) > 0 && index == 0;
    if (!strcmp(key, "DoAction"))
        return valid ? request_action(b, node, m) : sd_bus_reply_method_return(m, "b", false);
    const char *value = "";
    if (valid) {
        if (!strcmp(key, "GetName")) value = name[ENGLISH];
        else if (!strcmp(key, "GetLocalizedName")) value = name[lang];
        else if (!strcmp(key, "GetDescription")) value = description;
    }
    return sd_bus_reply_method_return(m, "s", value);
}

static const sd_bus_vtable actions[] = {
    SD_BUS_VTABLE_START(0),
    PROP("version", "u"), PROP("NActions", "i"),
    SD_BUS_METHOD("GetName", "i", "s", action, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_METHOD("GetLocalizedName", "i", "s", action, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_METHOD("GetDescription", "i", "s", action, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_METHOD("GetKeyBinding", "i", "s", action, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_METHOD("GetActions", "", "a(sss)", action, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_METHOD("DoAction", "i", "b", action, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_VTABLE_END
};

static void publish(struct bridge *b)
{
    struct snapshot previous = b->current;
    SDL_LockMutex(b->lock);
    bool stop = b->stop;
    if (b->registry[0]) b->current = b->pending;
    SDL_UnlockMutex(b->lock);
    finish_action(b, false);
    if (stop) { sd_event_exit(b->loop, 0); return; }
    if (!b->registry[0]) return;

    const struct snapshot *s = &b->current;
    bool active = s->summary[0] != 0;
    if (active != (previous.summary[0] != 0)) {
        sd_bus_emit_signal(b->bus, FRAME, SPI "Event.Window", active ? "Activate" : "Deactivate",
                           "siiva{sv}", "", 0, 0, "s", "MiFTP", 0u);
    }
    static const struct { uint32_t bit; const char *name; } changes[] = {
        {VISIBLE, "visible"}, {SHOWING, "showing"}, {ENABLED, "enabled"}, {SENSITIVE, "sensitive"},
        {MODAL, "modal"}, {MULTISELECTABLE, "multiselectable"}, {SELECTABLE, "selectable"},
        {SELECTED, "selected"}, {CHECKED, "checked"}, {ACTIVE, "active"}, {FOCUSED, "focused"}
    };
    for (size_t i = APP; i < COUNT; ++i) {
        const char *path = nodes[i].path;
        const char *name = name_of(s, i);
        if (strcmp(name, name_of(&previous, i)))
            sd_bus_emit_signal(b->bus, path, OBJECT, "PropertyChange", "siiva{sv}",
                               "accessible-name", 0, 0, "s", name, 0u);
        uint32_t bits = states(s, i), changed = bits ^ states(&previous, i);
        for (size_t j = 0; changed && j < SDL_arraysize(changes); ++j) {
            if (changed & changes[j].bit)
                sd_bus_emit_signal(b->bus, path, OBJECT, "StateChanged", "siiva{sv}",
                                   changes[j].name, !!(bits & changes[j].bit), 0, "i", 0, 0u);
        }
    }
    // Rows, menu items and dialog fields share stable paths within each
    // role. A new caption can signal keyboard movement within one path.
    enum node target = s->active;
    if (target > VIEW && (target != previous.active || strcmp(name_of(s, target), name_of(&previous, target)))) {
        sd_bus_emit_signal(b->bus, PANEL, OBJECT, "ActiveDescendantChanged", "siiva{sv}",
                           "", index_in_parent(target), 0, "(so)", b->name, nodes[target].path, 0u);
    }
    if (active && strcmp(s->summary, previous.summary))
        sd_bus_emit_signal(b->bus, PANEL, OBJECT, "Announcement", "siiva{sv}",
                           "", 1, 0, "s", s->summary, 0u); // ATSPI_LIVE_POLITE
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
    if (sd_bus_new(&b->bus) < 0 || sd_bus_set_address(b->bus, address) < 0 ||
        sd_bus_set_bus_client(b->bus, 1) < 0 || sd_bus_start(b->bus) < 0 ||
        sd_bus_attach_event(b->bus, b->loop, 0) < 0) return false;
    for (size_t i = APP; i < COUNT; ++i) {
        if (sd_bus_add_object_vtable(b->bus, NULL, nodes[i].path, ACCESSIBLE, accessible, b) < 0) return false;
        if (navigable(i) && sd_bus_add_object_vtable(b->bus, NULL, nodes[i].path, ACTION, actions, b) < 0)
            return false;
    }
    return sd_bus_add_object_vtable(b->bus, NULL, "/org/a11y/atspi/cache", SPI "Cache", cache, b) >= 0 &&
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
    sd_event_source_unref(b->deadline);
    sd_bus_message_unref(b->action);
    sd_bus_close_unref(b->session);
    sd_bus_close_unref(b->bus);
    sd_event_unref(b->loop);
    return 0;
}

static void wake(struct bridge *b)
{
    while (eventfd_write(b->wake, 1) < 0 && errno == EINTR) {}
}

// Return a pointer to a static identifier only. Recheck the pending
// snapshot here, then recheck focus, overlays and hit targets in Sol.
const char *miftp_atspi_take(struct bridge *b)
{
    SDL_LockMutex(b->lock);
    enum node target = b->requested;
    bool claim = !b->stop && target != APP && !b->claimed && !b->complete;
    if (claim) b->claimed = true;
    bool ready = claim && available(&b->pending, target);
    SDL_UnlockMutex(b->lock);
    return !claim ? NULL : ready ? identifier(target) : "";
}

void miftp_atspi_finish(struct bridge *b, bool accepted)
{
    SDL_LockMutex(b->lock);
    b->accepted = accepted;
    b->complete = true;
    SDL_UnlockMutex(b->lock);
    wake(b);
}

void miftp_atspi_label(struct bridge *b, const char *label)
{
    SDL_utf8strlcpy(b->label, label, sizeof b->label);
}

// The SDL thread assembles a fresh public snapshot while drawing a dirty
// frame. Strings are copied immediately. Never retain borrowed Blood memory.
void miftp_atspi_control(struct bridge *b, const char *id, size_t length, const char *label,
                         bool enabled, bool active, bool selected)
{
    for (size_t i = VIEW + 1; i < COUNT; ++i) {
        const char *key = identifier(i);
        if (strlen(key) != length || memcmp(key, id, length)) continue;
        struct control *c = &b->staging.controls[i];
        SDL_utf8strlcpy(c->name, label, sizeof c->name);
        c->enabled = enabled;
        c->selected = selected;
        if (active && c->name[0]) b->staging.active = i;
        return;
    }
}

// Reuse the one visible queue row already resolved by the renderer.
void miftp_atspi_queue(struct bridge *b, const char *label, bool selected)
{
    miftp_atspi_label(b, label);
    struct control *c = &b->staging.controls[QUEUE_ITEM];
    SDL_utf8strlcpy(c->name, label, sizeof c->name);
    c->enabled = true;
    c->selected = selected;
    b->staging.active = QUEUE_ITEM;
}

void miftp_atspi_set(struct bridge *b, const char *summary, bool showing, uint32_t language)
{
    struct snapshot *s = &b->staging;
    if (!showing || !*summary) {
        memset(s, 0, sizeof *s);
    } else {
        size_t n = SDL_utf8strlcpy(s->summary, summary, sizeof s->summary);
        // The renderer already resolved the focused public caption. Reuse
        // it for the child, keeping the parent title and one announcement.
        if (b->label[0] && (s->active == MENU_NODE || s->active == DIALOG_NODE)) {
            s->active = s->active == MENU_NODE ? MENU_ITEM : DIALOG_BUTTON;
            struct control *child = &s->controls[s->active];
            SDL_utf8strlcpy(child->name, b->label, sizeof child->name);
            child->enabled = true;
        }
        if (b->label[0] && n + 3 < sizeof s->summary) {
            if (n && s->summary[n-1] != '.') s->summary[n++] = '.';
            s->summary[n++] = ' ';
            SDL_utf8strlcpy(s->summary + n, b->label, sizeof s->summary - n);
        }
    }
    s->showing = showing;
    s->language = language < SDL_arraysize(locales) ? language : ENGLISH;
    b->label[0] = 0;
    SDL_LockMutex(b->lock);
    bool changed = memcmp(s, &b->pending, sizeof *s) != 0;
    if (changed) memcpy(&b->pending, s, sizeof *s);
    SDL_UnlockMutex(b->lock);
    memset(s, 0, sizeof *s);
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
