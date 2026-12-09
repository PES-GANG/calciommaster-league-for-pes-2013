/* mlplus.dll v4 - Kitserver 13 module for Master League+ (PES 2013 v1.04), 32-bit.
 *
 * Reads kitserver\mlplus_match.txt (home, away, user_side, pad_nav). Without it: no hooks.
 * With it: pins both teams in memory and, when pad_nav=1, presses virtual buttons on the
 * gamepad (DirectInput GetDeviceState + XInput) to pass the online notice (B), pick the
 * side (d-pad + confirm) and confirm team selection. Confirm / back are the DirectInput
 * button numbers the player has in settings.dat (pad_cross, pad_circle in the trigger file). It never presses anything on 3/18
 * (stadium / ball screen), so the match is started by the player.
 *
 * Build: i686-w64-mingw32-gcc -O2 -shared -static-libgcc -s -o ../assets/mlplus.dll mlplus.c -ldxguid
 */
#define DIRECTINPUT_VERSION 0x0800
#define CINTERFACE
#define COBJMACROS
#include <windows.h>
#include <dinput.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>

#define ADDR_MODE        0x016F07E8
#define ADDR_SCREEN      0x016F07F0
#define ADDR_CFG_PTR_1   0x019E8240
#define ADDR_CFG_PTR_2   0x019E8244
#define ADDR_XINPUT_IAT  0x013F8484

enum { PAD_NONE = 0, PAD_A, PAD_B, PAD_LEFT, PAD_RIGHT };

typedef struct { WORD wButtons; BYTE lt, rt; SHORT lx, ly, rx, ry; } XPAD;
typedef struct { DWORD packet; XPAD pad; } XSTATE;
typedef DWORD (WINAPI *XGetState)(DWORD, XSTATE *);
typedef HRESULT (WINAPI *GetStateFn)(void *, DWORD, void *);
typedef HRESULT (WINAPI *DI8Create)(HINSTANCE, DWORD, REFIID, void **, void *);

static volatile LONG g_press = PAD_NONE;
static volatile LONG g_seq = 1;
static GetStateFn g_origA, g_origW;
static XGetState g_origX;
static char g_dir[MAX_PATH];
static volatile LONG g_pad_reads, g_x_reads, g_pad_size;
static int g_cross = 1, g_circle = 0; /* DirectInput button indexes */

static void logf_(const char *fmt, ...) {
    char path[MAX_PATH + 32];
    FILE *f;
    va_list ap;
    snprintf(path, sizeof path, "%s\\log", g_dir);
    CreateDirectoryA(path, NULL);
    snprintf(path, sizeof path, "%s\\log\\mlplus.log", g_dir);
    f = fopen(path, "a");
    if (!f) return;
    fputs("[ML+] ", f);
    va_start(ap, fmt);
    vfprintf(f, fmt, ap);
    va_end(ap);
    fputc('\n', f);
    fclose(f);
}

static int readable(DWORD addr) { return !IsBadReadPtr((void *)(UINT_PTR)addr, 4); }
static DWORD rd32(DWORD addr) { return readable(addr) ? *(volatile DWORD *)(UINT_PTR)addr : 0; }

/* DIJOYSTATE (80 bytes) and DIJOYSTATE2 (272) share the first 80 bytes */
static void inject_dinput(void *dev, DWORD size, void *data) {
    BYTE *p = (BYTE *)data;
    LONG press = g_press;
    DIPROPRANGE range;
    if (size != sizeof(DIJOYSTATE) && size != sizeof(DIJOYSTATE2)) return;
    InterlockedIncrement(&g_pad_reads);
    g_pad_size = (LONG)size;
    if (press == PAD_A) p[48 + g_cross] = 0x80;
    else if (press == PAD_B) p[48 + g_circle] = 0x80;
    else if (press == PAD_LEFT || press == PAD_RIGHT) {
        *(DWORD *)(p + 32) = press == PAD_LEFT ? 27000 : 9000; /* POV hat */
        memset(&range, 0, sizeof range);
        range.diph.dwSize = sizeof range;
        range.diph.dwHeaderSize = sizeof range.diph;
        range.diph.dwHow = DIPH_BYOFFSET;
        range.diph.dwObj = 0; /* X axis */
        if (SUCCEEDED(IDirectInputDevice8_GetProperty((IDirectInputDevice8A *)dev, DIPROP_RANGE, &range.diph))
            && range.lMax > range.lMin)
            *(LONG *)p = press == PAD_LEFT ? range.lMin : range.lMax;
    }
}

static HRESULT WINAPI hookA(void *self, DWORD size, void *data) {
    HRESULT hr = g_origA(self, size, data);
    if (SUCCEEDED(hr) && data) inject_dinput(self, size, data);
    return hr;
}
static HRESULT WINAPI hookW(void *self, DWORD size, void *data) {
    HRESULT hr = g_origW(self, size, data);
    if (SUCCEEDED(hr) && data) inject_dinput(self, size, data);
    return hr;
}

static DWORD WINAPI hookX(DWORD user, XSTATE *st) {
    DWORD ret = g_origX(user, st);
    LONG press = g_press;
    if (user == 0 && ret == ERROR_SUCCESS && st) {
        InterlockedIncrement(&g_x_reads);
        if (press != PAD_NONE) {
            WORD mask = press == PAD_A ? 0x1000 : press == PAD_B ? 0x2000 : press == PAD_LEFT ? 0x0004 : 0x0008;
            st->pad.wButtons |= mask;
            st->packet += (DWORD)g_seq;
        }
    }
    return ret;
}

static void patch(void **slot, void *value, void **orig) {
    DWORD old;
    if (*slot == value || !VirtualProtect(slot, sizeof(void *), PAGE_READWRITE, &old)) return;
    *orig = *slot;
    *slot = value;
    VirtualProtect(slot, sizeof(void *), old, &old);
}

/* All DirectInput devices of one flavour share a vtable: patch it through a throwaway keyboard */
static void hook_dinput(void) {
    HMODULE m = LoadLibraryA("dinput8.dll");
    DI8Create create = m ? (DI8Create)(void *)GetProcAddress(m, "DirectInput8Create") : NULL;
    IDirectInput8A *a = NULL;
    IDirectInput8W *w = NULL;
    IDirectInputDevice8A *da = NULL;
    IDirectInputDevice8W *dw = NULL;
    if (!create) return;
    if (SUCCEEDED(create(GetModuleHandleA(NULL), DIRECTINPUT_VERSION, &IID_IDirectInput8A, (void **)&a, NULL))) {
        if (SUCCEEDED(IDirectInput8_CreateDevice(a, &GUID_SysKeyboard, &da, NULL))) {
            patch((void **)&da->lpVtbl->GetDeviceState, (void *)hookA, (void **)&g_origA);
            IDirectInputDevice8_Release(da);
        }
        IDirectInput8_Release(a);
    }
    if (SUCCEEDED(create(GetModuleHandleA(NULL), DIRECTINPUT_VERSION, &IID_IDirectInput8W, (void **)&w, NULL))) {
        if (SUCCEEDED(IDirectInput8_CreateDevice(w, &GUID_SysKeyboard, &dw, NULL))) {
            patch((void **)&dw->lpVtbl->GetDeviceState, (void *)hookW, (void **)&g_origW);
            IDirectInputDevice8_Release(dw);
        }
        IDirectInput8_Release(w);
    }
}

static void tap(LONG button) {
    InterlockedIncrement(&g_seq);
    InterlockedExchange(&g_press, button);
    Sleep(150);
    InterlockedIncrement(&g_seq);
    InterlockedExchange(&g_press, PAD_NONE);
}

static void write_teams(WORD home, WORD away) {
    DWORD ptrs[2] = { ADDR_CFG_PTR_1, ADDR_CFG_PTR_2 };
    int i;
    for (i = 0; i < 2; i++) {
        DWORD obj = rd32(ptrs[i]);
        if (obj >= 0x00400000 && obj < 0x7FFF0000 && !IsBadWritePtr((void *)(UINT_PTR)(obj + 0x1E), 4)) {
            *(volatile WORD *)(UINT_PTR)(obj + 0x1E) = home;
            *(volatile WORD *)(UINT_PTR)(obj + 0x20) = away;
        }
    }
}

static DWORD WINAPI worker(LPVOID unused) {
    char path[MAX_PATH + 32], line[128], side[16] = "home";
    int home = 0, away = 0, pad_nav = 0, side_tries = 0, team_taps = 0, b_taps = 0;
    DWORD start, entered, last = 0, mode, screen, prev_mode = 999, prev_screen = 999;
    FILE *f;
    (void)unused;
    snprintf(path, sizeof path, "%s\\mlplus_match.txt", g_dir);
    f = fopen(path, "r");
    if (!f) return 0; /* normal boot: stay idle */
    while (fgets(line, sizeof line, f)) {
        sscanf(line, "home=%d", &home);
        sscanf(line, "away=%d", &away);
        sscanf(line, "user_side=%15s", side);
        sscanf(line, "pad_nav=%d", &pad_nav);
        sscanf(line, "pad_cross=%d", &g_cross);
        sscanf(line, "pad_circle=%d", &g_circle);
    }
    fclose(f);
    DeleteFileA(path);
    if (home <= 0 || away <= 0) return 0;
    if (g_cross < 0 || g_cross > 31) g_cross = 1;
    if (g_circle < 0 || g_circle > 31) g_circle = 0;
    logf_("v4: home=%d away=%d lado=%s pad_nav=%d confirmar=%d volver=%d", home, away, side, pad_nav, g_cross, g_circle);
    if (pad_nav) {
        void *orig = NULL;
        hook_dinput();
        patch((void **)ADDR_XINPUT_IAT, (void *)hookX, &orig);
        g_origX = (XGetState)orig;
        logf_("hooks: dinputA=%d dinputW=%d xinput=%d", g_origA != NULL, g_origW != NULL, g_origX != NULL);
    }
    start = entered = GetTickCount();
    while (GetTickCount() - start < 180000) {
        DWORD now;
        Sleep(100);
        now = GetTickCount();
        mode = rd32(ADDR_MODE);
        screen = rd32(ADDR_SCREEN);
        if (mode != prev_mode || screen != prev_screen) {
            prev_mode = mode;
            prev_screen = screen;
            entered = now;
            logf_("estado %lu/%lu lecturas mando di=%ld(%ld bytes) xi=%ld",
                  mode, screen, g_pad_reads, g_pad_size, g_x_reads);
        }
        if (side_tries && mode == 2 && screen == 3) { logf_("volvio atras desde bandos: dejo de usar el mando"); pad_nav = 0; }
        if (mode == 3 && screen == 18) { logf_("pre-partido: no se aprieta nada mas"); break; }
        write_teams((WORD)home, (WORD)away);
        if (!pad_nav || now - entered < 800 || now - last < 1500) continue;
        if (mode == 1 && screen == 0 && b_taps < 4) {
            tap(PAD_B);
            b_taps++;
            last = GetTickCount();
        } else if (mode == 3 && screen == 11 && side_tries < 3 && strcmp(side, "none") != 0) {
            tap(strcmp(side, "away") == 0 ? PAD_RIGHT : PAD_LEFT);
            Sleep(500);
            if (rd32(ADDR_SCREEN) == 11) tap(PAD_A);
            side_tries++;
            last = GetTickCount();
        } else if (mode == 3 && screen == 15 && team_taps < 6) {
            tap(PAD_A);
            team_taps++;
            last = GetTickCount();
        }
    }
    InterlockedExchange(&g_press, PAD_NONE);
    logf_("fin: lecturas mando di=%ld xi=%ld", g_pad_reads, g_x_reads);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        char *slash;
        DisableThreadLibraryCalls(inst);
        GetModuleFileNameA(inst, g_dir, MAX_PATH);
        slash = strrchr(g_dir, '\\');
        if (slash) *slash = 0;
        CloseHandle(CreateThread(NULL, 0, worker, NULL, 0, NULL));
    }
    return TRUE;
}
