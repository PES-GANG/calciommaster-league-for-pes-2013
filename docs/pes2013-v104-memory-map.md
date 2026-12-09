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
