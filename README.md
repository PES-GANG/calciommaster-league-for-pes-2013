# Master League+ (PES 2013)

Aplicación compañera dedicada para **Pro Evolution Soccer 2013 (PC)** que devuelve el **Modo Liga / Copa Normal** (eliminado por Konami en PES 2013) y ofrece una **Liga Máster moderna** inspirada en [CalcioM](https://github.com/FabianZettl/calciom) (licencia MIT), conectada directamente a tu `EDIT.bin` y tus escudos del juego.

## Características principales
- **Lectura directa de tu PES 2013**: lee ligas, clubes, +8.800 jugadores, medias, tácticas (`EDIT.bin`) y escudos (`EDIT.bin`, `dt0f.img #2739`, `dt04.img #77`).
- **Modo Liga / Copa Normal**: campeonato de 1 o 2 ruedas, tabla con zonas de campeón / ascenso / liguilla / descenso, goleadores, asistentes, tarjetas y suspensiones, Copa Nacional paralela y Liguilla de Promoción — sin complicaciones financieras (y opción de modo Liga libre para registrar cualquier partido).
- **Modo Liga Máster**: todo lo anterior + mercado de fichajes y préstamos con negociación sobre los +8.800 jugadores de tu `EDIT.bin`, contratos y renovaciones, presupuesto, taquilla y premios, fatiga, lesiones, desarrollo de juveniles (OVR sincronizado a `EDIT.bin`) y temporadas infinitas con ascensos y descensos reales entre 1ª y 2ª división.
- **Módulos personalizables**: activa o desactiva finanzas, traspasos, fatiga, lesiones, desarrollo o suspensiones en cualquier momento.
- **Táctica 2D interactiva**: visualiza tu XI titular en las coordenadas reales de PES 2013, intercambia jugadores en 2 clics, cambia formaciones o calcula el Mejor XI automático evitando lesionados y suspendidos.
- **Puente seguro a PES 2013 + Lector en vivo (v1.04)**:
  - Respalda automáticamente tu original (`EDIT.bin.pes13manager-original` + sesión temporal) antes de escribir planteles, dorsales, progresión y XI titular, y **restaura tu `EDIT.bin` original byte por byte automáticamente** al cerrar `pes2013.exe` o al cerrar **Master League+**.
  - **Lector automático de resultados (`ReadProcessMemory`, solo lectura)**: lee en vivo desde `pes2013.exe` v1.04 el marcador, tiros, posesión, goleadores, asistencias y minutos para importar el partido en 1 clic.

## Uso rápido

### Ejecutable Windows (`.exe`)
Descarga o abre `Master.League+.0.1.10.exe`. Tus partidas se guardan automáticamente en `Documentos\Master League+\`.

### Desde código fuente (Python 3.10+)
```powershell
pip install -r requirements.txt
python run_manager.py          # Abre en tu navegador (http://127.0.0.1:8713)
python run_manager.py --window # Abre en ventana nativa de escritorio (WebView2)
```

### Compilar a `.exe`
```powershell
python -m PyInstaller --noconfirm "Master.League+.spec"
```

## Créditos y Licencia
- Inspirado en el concepto y arquitectura de [FabianZettl/calciom](https://github.com/FabianZettl/calciom) (MIT).
- Formatos binarios de PES 2013 basados en la documentación de `javierchileno33/pes-2013-conocimietnos` y `PES-13-OTPE`.
- Distribuido bajo licencia **MIT** (ver [LICENSE](LICENSE)).
