import customtkinter as ctk
from tkinter import filedialog
import paramiko
import os
import threading
import queue
import time
from concurrent.futures import ThreadPoolExecutor

# ---------------- CONFIGURACIÓN GENERAL ----------------

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

MAX_HILOS = 10
ruta_archivo = None
log_queue = queue.Queue()
exitos = 0
fallos = 0

# ---------------- FUNCIONES ----------------

def seleccionar_archivo():
    global ruta_archivo
    ruta_archivo = filedialog.askopenfilename(
        title="Selecciona archivo .rsc",
        filetypes=[("RouterOS Script", "*.rsc"), ("Todos los archivos", "*.*")]
    )
    if ruta_archivo:
        lbl_archivo.configure(text=f"📂 {os.path.basename(ruta_archivo)}")
    else:
        lbl_archivo.configure(text="Ningún archivo seleccionado")


def procesar_router(ip, usuario, password, simple_cmds, ruta_archivo):
    global exitos, fallos

    resultado = f"\n🔗 Conectando a {ip}...\n"

    try:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(ip, username=usuario, password=password,
                    look_for_keys=False, timeout=10)

        if ruta_archivo:
            sftp = ssh.open_sftp()
            nombre_remoto = os.path.basename(ruta_archivo)
            sftp.put(ruta_archivo, nombre_remoto)
            sftp.close()

            ssh.exec_command(f"/import file={nombre_remoto}")
            resultado += f"[{ip}] 🚀 Archivo aplicado\n"

        for cmd in simple_cmds:
            cmd = cmd.strip()
            if not cmd or cmd.startswith("#"):
                continue
            ssh.exec_command(cmd)
            time.sleep(0.3)

        ssh.close()
        resultado += f"[{ip}] ✅ Proceso completado\n"
        exitos += 1

    except Exception as e:
        resultado += f"[{ip}] ❌ Error: {e}\n"
        fallos += 1

    log_queue.put(resultado)


def aplicar_config():
    global exitos, fallos
    exitos = 0
    fallos = 0

    ips = text_ips.get("1.0", "end").strip().splitlines()
    usuario = entry_user.get().strip()
    password = entry_pass.get().strip()
    simple_cmds = text_simple.get("1.0", "end").strip().splitlines()

    if not ips or not usuario or not password:
        return

    text_log.configure(state="normal")
    text_log.delete("1.0", "end")
    text_log.configure(state="disabled")

    btn_apply.configure(state="disabled")

    progress_bar.set(0)

    total = len(ips)
    contador = 0

    def ejecutar():
        nonlocal contador
        with ThreadPoolExecutor(max_workers=MAX_HILOS) as executor:
            for ip in ips:
                executor.submit(
                    procesar_router,
                    ip.strip(),
                    usuario,
                    password,
                    simple_cmds,
                    ruta_archivo
                )
                contador += 1
                progress_bar.set(contador / total)

        btn_apply.configure(state="normal")
        log_queue.put("\n🎉 ===== PROCESO FINALIZADO =====\n")

    threading.Thread(target=ejecutar, daemon=True).start()
    actualizar_log()


def actualizar_log():
    while not log_queue.empty():
        msg = log_queue.get()
        text_log.configure(state="normal")
        text_log.insert("end", msg)
        text_log.configure(state="disabled")
        text_log.see("end")

        lbl_status.configure(text=f"✅ {exitos}   ❌ {fallos}")

    root.after(500, actualizar_log)


# ---------------- INTERFAZ ----------------

root = ctk.CTk()
root.title("AutoNet")
root.state("zoomed")

# ---- HEADER ----
header = ctk.CTkLabel(root, text="Configuracion Masiva de Routers",
                      font=ctk.CTkFont(size=24, weight="bold"))
header.pack(pady=15)

# ---- FRAME PRINCIPAL ----
main_frame = ctk.CTkFrame(root)
main_frame.pack(fill="both", expand=True, padx=20, pady=10)

main_frame.grid_columnconfigure(0, weight=1)
main_frame.grid_columnconfigure(1, weight=1)

# ---- PANEL IZQUIERDO ----
left_frame = ctk.CTkFrame(main_frame)
left_frame.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)

ctk.CTkLabel(left_frame, text="Credenciales").pack(pady=5)

entry_user = ctk.CTkEntry(left_frame, placeholder_text="Usuario")
entry_user.pack(pady=5, padx=10)

entry_pass = ctk.CTkEntry(left_frame, placeholder_text="Contraseña", show="*")
entry_pass.pack(pady=5, padx=10)

ctk.CTkLabel(left_frame, text="Lista de IPs").pack(pady=5)

text_ips = ctk.CTkTextbox(left_frame, height=150)
text_ips.pack(fill="x", padx=10, pady=5)

btn_file = ctk.CTkButton(left_frame, text="Seleccionar archivo .rsc",
                         command=seleccionar_archivo)
btn_file.pack(pady=5)

lbl_archivo = ctk.CTkLabel(left_frame, text="Ningún archivo seleccionado")
lbl_archivo.pack()

ctk.CTkLabel(left_frame, text="Script sencillo").pack(pady=5)

text_simple = ctk.CTkTextbox(left_frame, height=120)
text_simple.pack(fill="x", padx=10, pady=5)

btn_apply = ctk.CTkButton(left_frame, text="Aplicar Configuración",
                          command=aplicar_config,
                          fg_color="green")
btn_apply.pack(pady=15)

# ---- PANEL DERECHO (LOG) ----
right_frame = ctk.CTkFrame(main_frame)
right_frame.grid(row=0, column=1, sticky="nsew", padx=10, pady=10)

ctk.CTkLabel(right_frame, text="Log de Ejecución").pack(pady=5)

text_log = ctk.CTkTextbox(right_frame)
text_log.pack(fill="both", expand=True, padx=10, pady=5)
text_log.configure(state="disabled")

lbl_status = ctk.CTkLabel(right_frame, text="✅ 0   ❌ 0",
                          font=ctk.CTkFont(size=16))
lbl_status.pack(pady=5)

progress_bar = ctk.CTkProgressBar(right_frame)
progress_bar.pack(fill="x", padx=20, pady=10)
progress_bar.set(0)

root.mainloop()