// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Optional focus announcements for the custom SDL canvas. The desktop
// supplies localized public captions, never the contents of input fields.
// Linux exposes the structured AT-SPI tree in atspi.c instead.
#if defined(_WIN32) || defined(__APPLE__)
#include <SDL3/SDL.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#include <commctrl.h>
#include <ole2.h>
#include <initguid.h>
#include <uiautomationcore.h>
#include <uiautomationcoreapi.h>
#include <uiautomationclient.h>

// COM callers can outlive both the SDL window and the renderer. They
// only retain the current plain-text snapshot. The UI thread owns the
// observer and the window subclass, never a pointer back into Blood.
struct provider {
    IRawElementProviderSimple iface;
    LONG refs;
    SRWLOCK lock;
    HWND hwnd;
    BSTR status;
};

static ULONG WINAPI retain(IRawElementProviderSimple *iface)
{
    return InterlockedIncrement(&((struct provider *)iface)->refs);
}

static ULONG WINAPI release(IRawElementProviderSimple *iface)
{
    struct provider *p = (struct provider *)iface;
    ULONG left = InterlockedDecrement(&p->refs);
    if (!left) {
        SysFreeString(p->status);
        SDL_free(p);
    }
    return left;
}

static HRESULT WINAPI query(IRawElementProviderSimple *iface, REFIID id, void **out)
{
    if (!out) return E_POINTER;
    *out = NULL;
    if (!IsEqualIID(id, &IID_IUnknown) && !IsEqualIID(id, &IID_IRawElementProviderSimple))
        return E_NOINTERFACE;
    retain(iface);
    *out = iface;
    return S_OK;
}

static HRESULT WINAPI options(IRawElementProviderSimple *iface, enum ProviderOptions *out)
{
    (void)iface;
    if (!out) return E_POINTER;
    *out = ProviderOptions_ServerSideProvider;
    return S_OK;
}

static HRESULT WINAPI pattern(IRawElementProviderSimple *iface, PATTERNID id, IUnknown **out)
{
    (void)iface;
    (void)id;
    if (!out) return E_POINTER;
    *out = NULL;
    return S_OK;
}

static HRESULT WINAPI property(IRawElementProviderSimple *iface, PROPERTYID id, VARIANT *out)
{
    if (!out) return E_POINTER;
    VariantInit(out);
    struct provider *p = (struct provider *)iface;
    AcquireSRWLockShared(&p->lock);
    HRESULT hr = p->hwnd ? S_OK : (HRESULT)UIA_E_ELEMENTNOTAVAILABLE;
    if (SUCCEEDED(hr) && id == UIA_ItemStatusPropertyId && p->status) {
        V_BSTR(out) = SysAllocString(p->status);
        if (V_BSTR(out)) V_VT(out) = VT_BSTR;
        else hr = E_OUTOFMEMORY;
    }
    ReleaseSRWLockShared(&p->lock);
    // The standard HWND provider supplies the window's name and bounds.
    return hr;
}

static HRESULT WINAPI host(IRawElementProviderSimple *iface, IRawElementProviderSimple **out)
{
    if (!out) return E_POINTER;
    *out = NULL;
    struct provider *p = (struct provider *)iface;
    AcquireSRWLockShared(&p->lock);
    HWND hwnd = p->hwnd;
    ReleaseSRWLockShared(&p->lock);
    return hwnd ? UiaHostProviderFromHwnd(hwnd, out) : (HRESULT)UIA_E_ELEMENTNOTAVAILABLE;
}

static IRawElementProviderSimpleVtbl methods = { query, retain, release, options, pattern, property, host };

static void replace_status(struct provider *p, BSTR value, bool detached)
{
    AcquireSRWLockExclusive(&p->lock);
    if (detached) p->hwnd = NULL;
    SysFreeString(p->status);
    p->status = value;
    ReleaseSRWLockExclusive(&p->lock);
}

static LRESULT CALLBACK observe(HWND hwnd, UINT msg, WPARAM w, LPARAM l, UINT_PTR id, DWORD_PTR data)
{
    struct provider *p = (struct provider *)data;
    if (msg == WM_GETOBJECT && (LONG)l == UiaRootObjectId)
        return UiaReturnRawElementProvider(hwnd, w, l, &p->iface);
    if (msg == WM_KILLFOCUS || (msg == WM_ACTIVATE && LOWORD(w) == WA_INACTIVE))
        replace_status(p, NULL, false);
    if (msg == WM_NCDESTROY) {
        RemoveWindowSubclass(hwnd, observe, id);
        replace_status(p, NULL, true);
        UiaReturnRawElementProvider(hwnd, 0, 0, NULL);
    }
    return DefSubclassProc(hwnd, msg, w, l);
}

typedef HRESULT (WINAPI *notification_fn)(IRawElementProviderSimple *, enum NotificationKind,
                                         enum NotificationProcessing, BSTR, BSTR);
struct platform {
    struct provider *provider;
    notification_fn notify;
    bool com;
};

static bool attach(struct platform *a, SDL_Window *window)
{
    HWND hwnd = SDL_GetPointerProperty(SDL_GetWindowProperties(window), SDL_PROP_WINDOW_WIN32_HWND_POINTER, NULL);
    if (!hwnd) return false;
    struct provider *p = SDL_calloc(1, sizeof *p);
    if (!p) return false;
    p->iface.lpVtbl = &methods;
    p->refs = 1;
    p->hwnd = hwnd;
    InitializeSRWLock(&p->lock);
    if (!SetWindowSubclass(hwnd, observe, (UINT_PTR)p, (DWORD_PTR)p)) {
        release(&p->iface);
        return false;
    }
    a->provider = p;
    a->com = SUCCEEDED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED));
    // Notification events were added in Windows 10 version 1709.
    HMODULE module = GetModuleHandleW(L"uiautomationcore.dll");
    if (module) {
        FARPROC proc = GetProcAddress(module, "UiaRaiseNotificationEvent");
        memcpy(&a->notify, &proc, sizeof proc);
    }
    return true;
}

static BSTR wide_text(const char *text)
{
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, NULL, 0);
    if (n < 1) return NULL;
    BSTR value = SysAllocStringLen(NULL, n - 1);
    if (value && !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, value, n)) {
        SysFreeString(value);
        return NULL;
    }
    return value;
}

static bool publish(struct platform *a, const char *text, bool exercise)
{
    struct provider *p = a->provider;
    if (!p->hwnd) return false;
    if (!exercise && (GetForegroundWindow() != p->hwnd || GetFocus() != p->hwnd)) text = "";
    BSTR value = *text ? wide_text(text) : NULL;
    if (*text && !value) return false;
    replace_status(p, value, false);
    // Work on a copy. UI Automation can reenter the subclass during a call.
    VARIANT status;
    if (FAILED(property(&p->iface, UIA_ItemStatusPropertyId, &status))) return false;
    bool present = V_VT(&status) == VT_BSTR;
    bool valid = present == (*text != 0) && (!present || !wcscmp(V_BSTR(&status), value));
    if (!exercise && valid && present && UiaClientsAreListening()) {
        if (a->notify) {
            BSTR key = SysAllocString(L"MiFTP.focus");
            if (key) a->notify(&p->iface, NotificationKind_Other, NotificationProcessing_MostRecent,
                               V_BSTR(&status), key);
            SysFreeString(key);
        } else {
            VARIANT empty;
            VariantInit(&empty);
            UiaRaiseAutomationPropertyChangedEvent(&p->iface, UIA_ItemStatusPropertyId, empty, status);
        }
    }
    VariantClear(&status);
    return valid;
}

static void detach(struct platform *a)
{
    struct provider *p = a->provider;
    HWND hwnd = p->hwnd;
    if (hwnd) {
        RemoveWindowSubclass(hwnd, observe, (UINT_PTR)p);
        replace_status(p, NULL, true);
        UiaReturnRawElementProvider(hwnd, 0, 0, NULL);
    }
    release(&p->iface);
    if (a->com) CoUninitialize();
}

#else
// AppKit's accessibility announcement accepts an NSString and an
// NSDictionary. Their toll-free Core Foundation equivalents let this
// native adapter stay C, including in Blood's cross-target package.
#include <CoreFoundation/CoreFoundation.h>
extern const void *NSApp;
extern const CFStringRef NSAccessibilityAnnouncementRequestedNotification;
extern const CFStringRef NSAccessibilityAnnouncementKey;
extern void NSAccessibilityPostNotificationWithUserInfo(const void *, CFStringRef, CFDictionaryRef);

struct platform { SDL_Window *window; };

static bool attach(struct platform *a, SDL_Window *window)
{
    a->window = window;
    return NSApp && SDL_GetPointerProperty(SDL_GetWindowProperties(window),
                                           SDL_PROP_WINDOW_COCOA_WINDOW_POINTER, NULL);
}

static bool publish(struct platform *a, const char *text, bool exercise)
{
    if (!*text) return true;
    CFStringRef message = CFStringCreateWithCString(NULL, text, kCFStringEncodingUTF8);
    if (!message) return false;
    const void *keys[] = {NSAccessibilityAnnouncementKey};
    const void *values[] = {message};
    CFDictionaryRef info = CFDictionaryCreate(NULL, keys, values, 1, &kCFTypeDictionaryKeyCallBacks,
                                              &kCFTypeDictionaryValueCallBacks);
    bool valid = info && CFDictionaryGetValue(info, NSAccessibilityAnnouncementKey) == message;
    if (valid && !exercise && SDL_GetKeyboardFocus() == a->window)
        NSAccessibilityPostNotificationWithUserInfo(NSApp, NSAccessibilityAnnouncementRequestedNotification, info);
    if (info) CFRelease(info);
    CFRelease(message);
    return valid;
}

static void detach(struct platform *a)
{
    a->window = NULL;
}

#endif

struct announcer {
    struct platform native;
    char caption[768], previous[1536];
};

struct announcer *miftp_screen_open(SDL_Window *window)
{
    struct announcer *a = SDL_calloc(1, sizeof *a);
    if (a && attach(&a->native, window)) return a;
    SDL_free(a);
    return NULL;
}

void miftp_screen_close(struct announcer *a)
{
    if (!a) return;
    detach(&a->native);
    SDL_free(a);
}

void miftp_screen_caption(struct announcer *a, const char *caption)
{
    if (a) SDL_utf8strlcpy(a->caption, caption, sizeof a->caption);
}

// A blank summary invalidates the old caption, particularly on focus
// loss. A redraw of the same selection must not repeat an announcement.
static bool update(struct announcer *a, const char *summary, bool exercise)
{
    char value[sizeof a->previous];
    size_t n = SDL_utf8strlcpy(value, summary, sizeof value);
    if (n && a->caption[0] && n + 3 < sizeof value) {
        if (value[n-1] != '.') value[n++] = '.';
        value[n++] = ' ';
        SDL_utf8strlcpy(value + n, a->caption, sizeof value - n);
    }
    a->caption[0] = 0;
    if (!strcmp(a->previous, value)) return false;
    if (!publish(&a->native, value, exercise)) return false;
    SDL_utf8strlcpy(a->previous, value, sizeof a->previous);
    return true;
}

void miftp_screen_set(struct announcer *a, const char *text)
{
    if (a) update(a, text, false);
}

// Smoke-test the real window adapter and Unicode conversion without
// speaking into an active reader or using any user data.
bool miftp_screen_check(SDL_Window *window)
{
    const char *driver = SDL_GetCurrentVideoDriver();
    if (driver && !strcmp(driver, "dummy")) return true;
    struct announcer *a = miftp_screen_open(window);
    if (!a) return false;
    const char *item = "R\xc3\xa9sum\xc3\xa9 \xe6\xb0\xb4";
    miftp_screen_caption(a, item);
    bool ok = update(a, "MiFTP", true) && strstr(a->previous, item);
    miftp_screen_caption(a, item);
    ok = ok && !update(a, "MiFTP", true);
    miftp_screen_caption(a, "Ignored");
    ok = ok && update(a, "", true) && !a->previous[0] && !a->caption[0];
    miftp_screen_close(a);
    return ok;
}
#endif
