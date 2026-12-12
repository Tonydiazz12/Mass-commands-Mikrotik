# AutoNet - Bot de Configuración Masiva por SSH (MikroTik)

Herramienta de escritorio en Python con interfaz gráfica para conectarse de forma concurrente a múltiples equipos mediante **SSH** y ejecutar comandos en su terminal o cargar e importar scripts `.rsc` (probado principalmente en routers **MikroTik RouterOS**).

---

## Características principales

- **Interfaz gráfica moderna** en modo oscuro construida con `customtkinter`, con paleta sobria de operación de red, tarjetas KPI en tiempo real y soporte HiDPI.
- **Ejecución masiva y concurrente** configurable (`5`, `10`, `15`, `20` o `30` hilos en paralelo con `ThreadPoolExecutor`) y opción para detener ejecuciones en curso.
- **Carga e importación de scripts `.rsc`:** Sube el archivo seleccionado mediante **SFTP** al equipo remoto y ejecuta `/import file=<archivo.rsc>` (ideal para MikroTik RouterOS).
- **Ejecución de comandos directos:** Permite ingresar un bloque de comandos línea por línea (ignora líneas vacías y comentarios que inicien con `#`) e importar listas de IPs desde `.txt` o `.csv`.
- **Log estructurado con filtrado rápido:**
  - Filtros instantáneos de **Todos**, **Éxitos** y **Fallos** (también accesibles haciendo clic en las tarjetas de resumen) más búsqueda en tiempo real por IP o mensaje de error.
  - Dos vistas sincronizadas: **Resumen** (tabla ordenable por estado, IP, hora, duración y detalle, con columna **Copiar IP** de un clic, menú contextual con clic derecho, copia rápida con doble clic o `Ctrl+C` incluso con selección múltiple, y panel de inspección por equipo) y **Consola** (log cronológico con colores por estado).
  - Acciones rápidas sobre los resultados: **Copiar IPs** filtradas, **Cargar fallos** en la lista de IPs para reintentar y **Exportar** a `.csv` o `.txt`.
- **Empaquetable a `.exe`:** Incluye el archivo `Bot_Mikrotik.spec` para generar un ejecutable independiente con PyInstaller.

---

## Requisitos

- **Python 3.8+** (con `tkinter` incluido, estándar en instalaciones oficiales de Windows).
- Dependencias externas (listadas en `requirements.txt`):
  - `customtkinter`
  - `paramiko`

---

## Instalación y ejecución desde código fuente

1. **Clonar el repositorio:**
   ```bash
   git clone <URL_DEL_REPOSITORIO>
   cd <NOMBRE_DEL_REPOSITORIO>
   ```

2. **Crear y activar un entorno virtual (recomendado):**
   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - **Linux / macOS:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Instalar las dependencias:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Ejecutar la aplicación:**
   ```bash
   python Bot_Mikrotik.py
   ```

---

## Cómo usar la aplicación

1. **Credenciales:** Ingresa el `Usuario` y la `Contraseña` SSH compartidos por los equipos.
2. **Lista de IPs:** Pega o escribe las direcciones IP de los equipos, **una por línea**.
3. **Archivo `.rsc` (opcional):** Haz clic en **Seleccionar archivo .rsc** si deseas subir e importar un script de RouterOS vía SFTP.
4. **Script sencillo (opcional):** Escribe comandos de terminal (uno por línea). Las líneas vacías y las que comienzan con `#` se omiten automáticamente.
5. **Aplicar configuración:** Haz clic en **Aplicar configuración** y sigue el avance en el panel derecho (**Log de ejecución**). Puedes alternar entre **Todos**, **Éxitos** y **Fallos**, buscar por IP o error, cambiar entre vista **Resumen** y **Consola**, o usar **Cargar fallos** para reintentar únicamente los equipos con error.

> [!NOTE]
> Si seleccionas un archivo `.rsc` y además escribes comandos en **Script sencillo**, primero se subirá e importará el `.rsc` y después se ejecutarán los comandos línea por línea.

---

## Generar ejecutable (`.exe` en Windows)

El repositorio incluye `Bot_Mikrotik.spec` configurado para **PyInstaller** (modo ventana sin consola). Para compilarlo:

```bash
pip install pyinstaller
pyinstaller Bot_Mikrotik.spec
```

El ejecutable resultante se generará dentro de la carpeta `dist/`.

---

## Consideraciones técnicas y de seguridad

- **Autenticación:** La conexión SSH utiliza usuario y contraseña (`look_for_keys=False`) con un tiempo de espera (`timeout`) de 10 segundos por equipo.
- **Llaves de host SSH:** El cliente usa `paramiko.AutoAddPolicy()` para aceptar automáticamente las claves de host de equipos nuevos. Úsalo únicamente en redes confiables o bajo tu control.
- **Pruebas previas:** Se recomienda probar primero los comandos o archivos `.rsc` en un equipo de laboratorio antes de aplicarlos de forma masiva en producción.
- **Compatibilidad de ventana:** La interfaz utiliza `root.state("zoomed")` para iniciar maximizada en Windows.

---

## Estructura del proyecto

```text
├── Bot_Mikrotik.py      # Código fuente principal e interfaz gráfica
├── Bot_Mikrotik.spec    # Especificación de compilación para PyInstaller
├── requirements.txt     # Dependencias de Python
├── .gitignore           # Exclusiones para Git (build/, dist/, entornos, etc.)
└── README.md            # Documentación del proyecto
```
