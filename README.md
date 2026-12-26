# logSoldadura: log de soldadura US (adquisidor + web en el servidor)

Pasa al servidor la app de pruebas `doorNuevo/Proyecto/LogSoldadura/PC`, que corre en Docker en la laptop. Esa app **no se tocó** y sigue sirviendo para pruebas.

```
PLC US1 / US2 (DB_LogSold v1.2) ──snap7──► ADQUISIDOR (PC de planta; hoy la laptop)
                                              │ buffer local data/buffer.sqlite
                                              ▼ (store-and-forward)
                       SQL Server 172.17.132.153 · Mantenimiento.[737d].door_*
                                              ▲ SELECT
                                    WEB (servidor, Docker, :3109) ──SELECT NOLOCK──► TB-L (cliente)
```

| Pieza | Qué hace | Escribe en |
|---|---|---|
| `adquisidor/` | Lee `DB_LogSold` de los PLC y manda cada cuna a SQL Server | Solo `door_cunas`, `door_puntos` y `door_estado` |
| `web/` | Log, `/analisis`, `/secuencia`, `/informe` y `/admin` | Solo `door_set_recetas` (sets de cunas, desde `/admin`) |
| `sql/` | Scripts para crear las tablas. **Los corrés vos** | – |

**TB-L sigue en solo lectura**, igual que hoy: SELECT fijos con parámetros, `READ UNCOMMITTED` y `NOLOCK`.

---

## 1. Puesta en marcha (en este orden)

1. **SQL**, con un usuario que pueda crear objetos en Mantenimiento:
   1. `sql/01_crear_door.sql`: crea el esquema `[737d]` (si no existe) y las 4 tablas `door_`. Es idempotente.
   2. `sql/02_recetas_door.sql`: carga los nombres de las recetas (los mismos que tiene hoy `config.ini`).
   3. `sql/03_permisos_sugeridos.sql`: **opcional, no se usa (decisión del 20/12).** Crea los roles `door_escritor` y `door_lector`. El adquisidor y la web usan el mismo usuario de scadaMtto, que ya tiene permiso sobre `[737d]`. Para confirmarlo, conectate con ese usuario y corré `SELECT HAS_PERMS_BY_NAME('[737d].[door_cunas]','OBJECT','INSERT')`: tiene que dar 1.
   4. `sql/04_verificacion.sql`: consultas de control. Se puede correr en cualquier momento.
   5. `sql/05_sets_door.sql`: crea `door_set_recetas` (qué recetas tiene cada set de cunas) y carga los sets iniciales, solo si la tabla está vacía. Es idempotente y no pisa lo que se haya cambiado desde `/admin`.
2. **Historial**, para que la web arranque con lo que ya tenés:
   1. En la laptop, `LogSoldadura\PC\copiar_base.bat` copia `logsold.sqlite`.
   2. Importá esa copia con `importar.cmd` o `logsold importar ruta\logsold.sqlite`.
   3. Después, si querés, importá los CSV de `LogSoldadura\DATA`. Ya están dentro de la base, así que no agregan nada.
   - **Primero la base y después los CSV.** El importador completa `fecha_real` solo si está vacía, nunca la pisa. Si entrara primero un CSV viejo, que no trae `fecha_real` y la estima, dejaría la fecha estimada.
   - Los CSV no traen `pts_rec`/`pts_ok`, así que entran con `[0,0,0,0]`.
3. **Web en el servidor**: ver la sección 3.
4. **Adquisidor**: en la laptop, `correr.cmd` mientras no haya PC (ver la sección 2).

## 2. Adquisidor (`adquisidor/`)

Sigue los mismos patrones que `scadaMtto`: un exe de PyInstaller, el watchdog, la tarea como SYSTEM, `preparar_pc.ps1`, `stop.flag`, instancia única y loguru. El lector del PLC es **el mismo código** de la app de pruebas: doble lectura, detección de reset del log, cunas perdidas y desfase del reloj del PLC.

**Cómo escribe:**
- Guarda cada cuna en el buffer local (`data/buffer.sqlite`) con `sync = 0`.
- El *writer* la manda a SQL Server: cada cuna con sus puntos, en una transacción.
- Recién después del commit la marca `sync = 1`.
- Si se cae la red o la base, sigue leyendo el PLC y no se pierde nada. Cuando vuelve, manda lo pendiente.
- **No duplica:** `door_cunas` tiene `UNIQUE (linea, nro, fecha_plc)`. Se puede reenviar, reimportar o tener la laptop y la PC escribiendo a la vez.
- Cada 30 s actualiza `door_estado`, que es el *heartbeat* que mira la web. Pasados 120 s sin reporte, la web muestra la línea desconectada y "el adquisidor no reporta hace N min".
- El buffer local borra lo que ya envió hace más de 90 días (`retencion_dias`).

**Configuración:** `config/site.toml`, que se arma copiando `site.example.toml`. No se versiona.
- La password puede ir ahí o en la variable `LOGSOLD_DB_PASSWORD`.
- El usuario SQL necesita escribir en `door_cunas`, `door_puntos` y `door_estado`. El de scadaMtto sirve.

**Comandos** (`logsold.exe <cmd>`, o `python main.py <cmd>` en desarrollo):

| Comando | Qué hace |
|---|---|
| *(nada)* | El servicio |
| `probe` | Conecta a cada PLC y lee la cabecera del log |
| `leer` | Muestra la última cuna de cada línea. No guarda nada |
| `testdb` | Conecta a SQL Server y hace solo SELECT |
| `importar ARCHIVO` | Importa `logsold.sqlite` o un CSV. Solo lee el archivo de origen |

**Paquete:** `cd adquisidor && ./build.sh` corre los tests, compila `logsold.exe`, valida los `.ps1` y deja `release/logSoldadura_vN.zip`. Con `--con-credenciales` incluye `site.toml`, que **trae la password**.

### En la laptop (mientras no haya PC)
- Correr el exe con `correr.cmd`. Puede convivir con el Docker de pruebas: los dos solo leen del PLC.
- **No correr `preparar_pc.ps1` en la laptop:** desactiva Windows Update y cambia la energía.
- Solo se lee mientras la laptop está conectada. Más de unas 4 h desconectada (100 cunas por línea) **pierde cunas**: el 18/12 antes de las 07:42 y el 19/12 no hay datos.

### Qué hace falta para la PC de adquisición
1. **La PC:** encendida 24/7, tipo mini PC, con Windows 10/11. En el BIOS: *Restore after AC Power Loss = Power On* y *ErP Ready = Disabled*.
2. **Placa a la red de los PLC US:** US1 `192.168.10.1` y US2 `192.168.10.101`, puerto 102. Lleva una IP fija libre de esa subred y **sin gateway**. Si en el medio hay un MikroTik, se usa el esquema dst-nat + masquerade del README de scadaMtto.
3. **Placa o Wi-Fi a la red de IT:** tiene que llegar a `172.17.132.153:1433` y es la **única** placa con gateway.
4. **PLC:** PUT/GET habilitado y `DB_LogSold` no optimizado. Ya está así, porque la app de pruebas funciona.
5. **Usuario SQL** que escriba en `door_*`. El de scadaMtto sirve.
6. **No hace falta instalar Python ni Docker:** es un exe. En la PC, descomprimir en `C:\logSoldadura` y seguir el `LEEME.txt` del paquete:
   1. `site.toml`;
   2. `diagnostico.cmd`;
   3. `preparar_pc.ps1` como Administrador;
   4. reiniciar.

## 3. Web (`web/`)

Usa la misma infraestructura que scadaMtto/web, pero en Python: `http.server` de la stdlib + `pymssql`, en `python:3.12-slim`. Son los mismos 3 HTML de la app de pruebas.

El proyecto es un repo git (rama `main`), igual que scadaMtto. En el servidor se clona una vez y después cada despliegue hace `git pull` solo. Desde Git Bash (o bash en Linux):

```bash
git clone <url-del-repo> logSoldadura      # la primera vez
cd logSoldadura/web
./deploy.sh            # la primera vez pide los datos y arma infraestructura/.env
./deploy.sh --setup    # para rehacer la configuracion
./deploy.sh --sin-pull # sin tocar git (carpeta copiada a mano, o sin remoto)
```

Para actualizar: en la laptop `git push`, en el servidor `./deploy.sh`. Si hay cambios locales sin commit en el servidor, el deploy se niega a seguir.

**Probar en la laptop:** el mismo `./deploy.sh --sin-pull` funciona con Docker Desktop. Usa el puerto 3109, que no choca con la app de pruebas (8080) ni con scadaMtto (3108). En Windows, `host.docker.internal` resuelve a la IP de la LAN, así que un SQL Server publicado solo en 127.0.0.1 no pasa la prueba TCP del paso 1b.

Cuando termina, queda en `http://<ip-del-servidor>:3109` (con `restart: always` y healthcheck sobre `/api/health`). Lo que hace `deploy.sh`:
- prueba TCP a la base desde el host y desde un contenedor (por el problema de la subred Docker 172.17);
- prueba TB-L;
- construye y levanta con `--force-recreate`;
- espera a que esté sano y hace una prueba de humo.

El asistente pide:
- **Mantenimiento:** el usuario de scadaMtto. Lee `door_*` y escribe solo `door_set_recetas`.
- **Admin:** el usuario y la clave de `/admin`. Si la clave se deja vacía, `/admin` queda deshabilitado.
- **TB-L:** usuario de solo lectura, como el de hoy. Si se deja vacío, `/secuencia` dice "sin conexión" y el resto funciona.
- **Puestos:** DL02 y DR02.
- **Puerto:** 3109.

Las passwords quedan solo en `infraestructura/.env` (permisos 600, no se versiona).

**Diferencias con la app de la laptop:**
- **Estado:** se ve qué equipo es el adquisidor, la hora del último reporte, las cunas "sin enviar" y el aviso de adquisidor caído.
- **Análisis:** la única fuente es la base. Los CSV viejos se importan con el adquisidor.

### Sets de cunas, informe y admin (26/12)

**Sets de cunas.** Cada receta pertenece a un set: es el juego de cunas que se usa. El mismo número de receta vale para US1 y US2.
- Se guardan en `door_set_recetas` (lo crea `sql/05`).
- Sets iniciales: **Set 1** = 12 20 14 22 17 13 21 15 · **Set 2** = 7 5 1 4 8 6 3 2.
- La columna **Set** aparece en `/secuencia` y en `/informe`.
- Si la tabla no existe, la columna sale vacía y el resto funciona igual.

**`/admin`** edita los sets: qué recetas tiene cada set, agregar o quitar sets, y la lista de recetas con su nombre para orientarse.
- Pide usuario y clave con HTTP Basic: el navegador muestra su ventanita.
- Las credenciales salen de `ADMIN_USUARIO` / `ADMIN_PASSWORD` en `infraestructura/.env`. Las pide el asistente de `deploy.sh`.
- Sin `ADMIN_PASSWORD`, el admin queda deshabilitado.
- Guardar reemplaza toda la configuración en una sola transacción y valida antes de tocar nada: cada receta en un solo set, receta entre 0 y 999.

**`/informe`**: desde/hasta (rango máximo 31 días), con filtros por línea, lector (H/X), set y "solo a revisar".
- **Fecha y hora van por separado.** Al elegir una fecha, "desde" queda en 00:00 y "hasta" en 23:59, y la hora se puede cambiar. "Hasta" incluye el minuto entero: 10:30 trae hasta 10:30:59.
- **Secuencia opcional en cada extremo.**
  - **Sec. desde:** el informe arranca en la *primera* vez que aparece esa secuencia a partir de la fecha "desde", en el primer panel de esa orden.
  - **Sec. hasta:** termina en la *última* vez que aparece antes de la fecha "hasta", en el último panel de esa orden (las dos líneas).
  - El corte es por hora, así que el paso de 999 a 0 no molesta: 879 → 341 trae 879…999, 0…341. Lo que se soldó en el medio entra aunque sea de otra secuencia (por ejemplo, stock).
  - Se usa la numeración del lector del filtro, o la del cliente (H) si está en "Todos".
  - Si la secuencia no aparece en el rango, o si la de "hasta" quedó antes que la de "desde", da error y pide ampliar las fechas.
- **Columnas:** cada soldadura del cliente (TB-L) con secuencia, orden, referencia, lado, resultado, receta, set y la cuna de nuestro log que le corresponde (nro, total, ciclos, timeouts, faltantes).
- **Estado:**
  - **Revisar:** NOK del cliente, timeouts o puntos faltantes.
  - **Sin log:** no se encontró la cuna.
  - **OK:** todo lo demás.
- **Emparejamiento:** es el mismo de `/secuencia` (`app/emparejar.py`), aplicado por bloques de 150 soldaduras. Con datos de prueba da el mismo resultado que alinear todo de una vez.
- **Descargas:**
  - **Excel:** todas las filas, con filtros de columna y las filas a revisar pintadas.
  - **PDF:** A4 apaisado, hasta 5000 filas. Si hay más, pide achicar el rango o filtrar.
  - En pantalla se ven hasta 3000 filas.
- **Dependencias nuevas de la imagen:** `openpyxl` y `reportlab`. Las dos instalan sin compilar.

**Desarrollo:** `./dev.sh build`. Monta `app/` por bind-mount; después de cambiar un `.py`, correr `./dev.sh restart`.

## 4. Qué se probó (20/12, en la laptop, contra un SQL Server **local descartable** en Docker, nunca contra la base real)

**SQL:**
- Los 4 scripts corren.
- Son idempotentes: se corrieron 2 veces.
- Con los permisos de `door_escritor`, el adquisidor anda completo.
- `door_lector` no puede escribir: se intentó un INSERT y fue denegado.

**Importador:**
- Con una copia de la base de la laptop (5641 cunas, 101791 puntos), las cantidades y la suma de ms son idénticas.
- Se reimportó dos veces y con los 4 CSV: 0 duplicados.

**Web (en contenedor), contra la app de la laptop con el mismo rango de fechas, idénticos:**
- `resumen`, `mapa`, `serie`, `cunas`, `cuna`, `analisis` y `export.csv` (byte a byte);
- `/api/sec/estado` y `/api/sec/buscar` contra TB-L real (solo SELECT).

**Adquisidor** con 2 PLC simulados (snap7, reloj del PLC 12 años atrasado):
- cunas en vivo;
- 23 cunas perdidas detectadas;
- desfase medido y `fecha_real` correcta;
- reset del log del PLC;
- PLC caído y reconexión;
- **SQL caído 30 s:** las cunas quedan en el buffer y después se envían todas, sin duplicar;
- parada limpia con `stop.flag` (código 0);
- segunda instancia rechazada (código 3).

**Build:**
- 9 tests unitarios;
- exe generado;
- `.ps1` validados;
- `preparar_pc.ps1 -Verificar` corre.

**`deploy.sh` en la laptop:**
- Se corrió completo con `--sin-pull` contra el SQL descartable, con dos logins distintos: `door_lector` para Mantenimiento y un lector solo de TB-L.
- Resultado: build, healthcheck y prueba de humo OK.
- Se saltó la prueba TCP del host del paso 1b (ver la nota de `host.docker.internal`).
- Si TB-L conecta pero la consulta falla, ahora lo avisa.

**Sets, informe y admin (26/12), contra el SQL descartable con una TB-L falsa (`web/tests/datos_prueba.py`, un día sintético de 1126 soldaduras):**
- `sql/05` corrido dos veces: la segunda no tocó los datos.
- `deploy.sh` completo, incluida la imagen con openpyxl y reportlab.
- Corte por secuencia (`--sec-inicial 800` en los datos de prueba, para pasar por 999 → 0): 879 → 300, solo desde, solo hasta, secuencia inexistente, hasta antes que desde, valor inválido. Se ve en pantalla, en el Excel y en el PDF.
- `/informe`: totales, cada filtro y sus combinaciones, y errores (fechas faltantes, invertidas, rango de más de 31 días, línea o set inválidos).
- El emparejamiento por bloques da lo mismo que el completo (512/512 en US1).
- Excel: se abrió con openpyxl; filas, filtros y colores OK. PDF: revisado visualmente.
- `/admin`: 401 sin clave o con clave mala, guardado, validaciones (receta repetida, fuera de rango, texto) y el set reflejado en `/secuencia` e `/informe`.
- Sin la tabla `door_set_recetas` y sin `ADMIN_PASSWORD`: la web sigue andando.
- Las 3 páginas vistas en el navegador.

**No probado:**
- contra los PLC reales y la base real;
- `/informe` contra la TB-L real: no se sabe cuánto tarda un rango de 31 días, ni si hay índice por `Fecha` en `Produccion_Secuencia`;
- el `deploy.sh` en el servidor y el flujo `git clone`/`pull` (todavía no hay remoto);
- la tarea programada y el watchdog en una PC dedicada.

**Pendiente de confirmar:** el emparejamiento panel → cuna de `/secuencia` da 0 en las secuencias probadas, igual que la app de la laptop. Esas secuencias caen en horarios sin log (laptop desconectada). Con el adquisidor corriendo continuo, hay que verificarlo con una secuencia reciente.
