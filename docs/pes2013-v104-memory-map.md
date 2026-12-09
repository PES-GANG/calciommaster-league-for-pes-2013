# Mapa de memoria verificado — `pes2013.exe` v1.04 (PC, RELOADED / CPL)

Verificado en vivo el 8 dic 2026 mediante lectura `ReadProcessMemory` (solo lectura) durante un partido de Exhibición **CD Palestino (`2244`) vs Audax Italiano (`2240`)** (`0-0` → `1-0` → `2-0`).

## Direcciones estáticas verificadas

| Dirección | Tipo | Campo | Notas |
|---|---|---|---|
| `0x015DFF8C` | `u32` | `home_team_id` | ID del club local (coincide con `EDIT.bin`) |
| `0x015DFF90` | `u32` | `away_team_id` | ID del club visitante |
| `0x019E8240` | `ptr` | Configuración de partido (copia 1) | `+0x1E` `u16` local, `+0x20` `u16` visita |
| `0x019E8244` | `ptr` | Configuración de partido (copia 2) | `+0x1E` `u16` local, `+0x20` `u16` visita |
| `0x01A25220` | struct | Bloque de estadísticas **Local** | Stride `0x33C` (828 B) hasta Visitante |
| `0x01A2555C` | struct | Bloque de estadísticas **Visitante** | Mismo layout que Local |
| `0x016F0BF0` | `4 × u8` | Minutos de los últimos goles | Más reciente primero (`0xFF` = vacío) |
| `0x016F0BF4` | `4 × u16` | Player IDs de los últimos goles | Más reciente primero (`EDIT.bin` `player_id`) |
| `0x01A25E30` | `18 × u8` | Mapa casillero partido → plantel **Local** | Traduce titulares `0..10` y suplentes ingresados `11..17` al casillero real `0..31` de `EDIT.bin` (`0xFF` = sin usar) |
| `0x01A25E42` | `18 × u8` | Mapa casillero partido → plantel **Visitante** | Verificado con Damián Pizarro (ingresó en `slot 11` → `0x15` = casillero `21` de `EDIT.bin`) |

## Layout del bloque de estadísticas (`0x01A25220` / `0x01A2555C`)

| Offset | Tipo | Campo |
|---|---|---|
| `+0x00` | `u16` | Goles 1.er tiempo |
| `+0x02` | `u16` | Goles 2.º tiempo |
| `+0x04` | `u16` | Goles 1.er tiempo prórroga |
| `+0x06` | `u16` | Goles 2.º tiempo prórroga *(Total = suma de los 4 `u16`)* |
| `+0x08` | `u16` | Goles totales (`3` - `1`) |
| `+0x0E` | `u16` | Tiros totales (`11` - `7`) |
| `+0x12` | `u16` | Tiros a puerta (`10` - `2`) |
| `+0x14` | `u16` | Faltas cometidas (`10` - `1`) |
| `+0x16` | `u16` | Fueras de juego (`4` - `1`) |
| `+0x1C` | `u8` | Tarjetas amarillas del equipo |
| `+0x1D` | `u8` | Tarjetas rojas del equipo |
| `+0x20` | `u32` | Ticks de posesión (`% = round(100 * H / (H + A))`) |
| `+0x24` | `18 × 0x2C` | Arreglo por jugador (índice = casillero del plantel `0..17`) |

### Registro por jugador (44 bytes, stride `0x2C`, espejo exacto del bloque de equipo)
- `+0x00..+0x07` (`4 × u16`): Goles del jugador `[1T, 2T, Prórroga 1T, Prórroga 2T]` (verificado con doblete 1T+2T de Ronnie Fernández)
- `+0x08` (`u16`): Tiros al arco
- `+0x0C` (`u16`): Asistencias
- `+0x0E` (`u16`): Tiros totales
- `+0x14` (`u16`): Faltas cometidas
- `+0x1C` (`u8`): Tarjetas amarillas (verificado con Enzo Roco `1` y Nicolás Meza `1`)
- `+0x1D` (`u8`): Tarjetas rojas (verificado con expulsión de Nicolás Meza `1`, `0x0101` = `257`)

## Preselección y salto directo al Pre-Partido (`OPTION.bin` + `mlplus.dll` v2)

| Dirección | Tipo | Campo | Valores verificados |
|---|---|---|---|
| `0x016F07E8` | `u32` | Grupo de modo / escena | `0` = Título/Logos, `1` = Menú Principal (`TOP_MENU`), `2` = Opciones, `3` = Exhibición (`gmExhibition`) |
| `0x016F07F0` | `u32` | Sub-pantalla activa | `0` = Título, `2` = Menú Principal, `11` (`0x0B`) = Selección de bandos, `18` (`0x12`) = Selección de equipos / Pre-Partido |
| `0x019ED880` | `u32` | Bandera Pre-Partido #1 | `0` hasta Selección de equipos; pasa a `1` al cargar el menú Pre-Partido (*Partido / Estrategia / Uniforme / Estadio*) |
| `0x019ED90C` | `u32` | Bandera Pre-Partido #2 | `0` hasta Selección de equipos; pasa a `1` en Pre-Partido |
| `0x013F8484` | `IAT ptr` | `XINPUT9_1_0.dll!XInputGetState` | Hook temporal en la IAT de `pes2013.exe` usado por `mlplus.dll` para inyectar botones XInput (`A`, `START`, `DPAD_LEFT/RIGHT`) en el mando 1 y restaurado al instante de llegar a Pre-Partido |

- **`OPTION.bin` (cifrado con el mismo esquema CRC16/CRC32/LCG que `EDIT.bin`)**:
  - `0x33E` (`u16`): último equipo **Local** usado en Exhibición (cargado en `*(0x019E8240)+0x1E` y `*(0x019E8244)+0x1E` al iniciar `pes2013.exe`).
  - `0x340` (`u16`): último equipo **Visitante** usado en Exhibición (cargado en `*(0x019E8240)+0x20` y `*(0x019E8244)+0x20`).
- **Opción B (`mlplus.dll`, módulo Kitserver 13 x86)**: cargado por `kload.dll` vía `dll = mlplus` en `kitserver\config.txt`. Lee `kitserver\mlplus_match.txt` (`home`, `away`, `user_side`, `auto_nav`), mantiene ambos clubes en memoria, engancha `XInputGetState` en la IAT y conduce la máquina de estados real (`Título → Menú Principal → Selección de bandos → Selección de equipos → Pre-Partido`), con respaldo automático por teclado `SendInput` si no hay mando XInput conectado.
- **Opción A (respaldo externo sin Kitserver)**: parchea temporalmente `OPTION.bin` (`0x33E`/`0x340`) antes de lanzar `pes2013.exe`, sincroniza `*(0x019E8240)`/`*(0x019E8244)` vía `WriteProcessMemory` y usa la misma máquina de estados vía `ReadProcessMemory` + `SendInput`. Tanto `EDIT.bin` como `OPTION.bin` y `mlplus_match.txt` se restauran automáticamente al cerrar `pes2013.exe`.

## Corrección v0.1.11
- `modo=2 pantalla=3` es la **selección de modo de Exhibición** (cursor en partido amistoso), no Opciones.

## Corrección v0.1.12
- Flujo real: `3/11` bandos → `3/15` selección de equipos → `3/18` **Pre-Partido** (estadio/pelota) → `1/1` partido. En `3/18` no se aprieta nada; las banderas pre-partido quedaron en 0.

## v0.1.13
- `kserv.dll` depende de `libpng13.dll` y `zlib1.dll`; si solo están en `kitserver\\`, el log muestra `kserv ... ERROR!` y no cargan los uniformes. Se copian junto a `pes2013.exe`.
- `mlplus.dll` v3 (C, `mlplus_dll/mlplus.c`) simula el mando por DirectInput y XInput en `1/0` (B), `3/11` (cruceta + A) y `3/15` (A). Sin verificar en el juego.

## Teclas de menú (`settings.dat`) — v0.1.10
- Confirmar en los menús es la acción **Cruz** del teclado (por defecto la tecla **X**), no Enter; con Enter el salto se quedaba en el título.
- En `Documents\\KONAMI\\Pro Evolution Soccer 2013\\settings.dat`, tras el GUID `GUID_SysKeyboard` vienen entradas de 4 bytes `[0, DIK, eje, acción]`; acción `2` = Cruz, `8`/`9` = Start/Select.
- Desde v0.1.10 la app envía las teclas (`mlplus.dll` solo fija los equipos, `auto_nav=0`). Registro: `kitserver\\log\\mlplus_nav.log`.
