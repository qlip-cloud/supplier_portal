# documenteme-log-bloat

Objetivo: reducir el crecimiento de la DB por logs de documenteme: no guardar respuestas completas/binarias en intentos, deduplicar intentos repetidos con fecha y contador, compactar los logs de sync y evitar las filas `Version` generadas por bookkeeping de sync.

Branch: `fix/documenteme-log-bloat` (desde `develop-documenteme`).
Delivery: work-unit commits en la feature branch. Tests: `env/bin/python -m pytest <archivo> -q` (desde la raiz del bench).

## Specs

- S1. `qp_SP_DetailSyncAttempt` no guarda respuestas completas ni contenido binario/base64 (`lAttached[].Nvdoc_file`): guarda solo un resumen compacto y acotado (tope 2000 caracteres). Exito: `Result`/`Description`, cantidad de lineas de detalle y nombres/tipos de adjuntos (sin contenido). Error: mensaje/respuesta corta truncada a 2000 caracteres.
- S2. En `qp_SP_DetailSyncAttempt` los intentos repetidos con la misma firma (`status` + `error_message` + resumen de respuesta) para la misma linea se deduplican: una sola fila con `first_attempt_date`, `attempt_date` actualizada al ultimo intento, `attempt_count` y `fingerprint`; una respuesta distinta agrega una fila nueva. Registrar el intento actualiza/inserta la child row directo sin reescribir `qp_SP_DocumentSyncLine` ni crear `Version`.
- S3. `qp_SP_DocumentSyncLog` guarda solo un resumen del listado (`Result`, `Description`, cantidad de documentos; en error, mensaje truncado) en `response`; no guarda el listado completo. Mantiene `payload`.
- S4. La resincronizacion de `qp_SP_DocumentSyncLine` (`create_sync_line`) no crea `Version` cuando solo cambia el link `document_sync_log`: lo actualiza con `frappe.db.set_value`; solo persiste con `save()` (y Version) si cambio algun dato de negocio del origen. `mark_line_completed` y `mark_arrived_final` tampoco crean `Version` innecesario.
- S5. `qp_SP_EventLog` deduplica fallos repetidos con el mismo mensaje/resultado para el mismo documento y codigo de evento: actualiza `attempt_date`, preserva `first_attempt_date`, incrementa `attempt_count`; no agrega filas nuevas si es identico. Un resultado distinto o exito tras fallo sigue agregando fila. El reenvio exitoso sobre fila exitosa mantiene la actualizacion en sitio y suma al contador.
- S6. Patch idempotente `compact_documenteme_logs` (registrado en `patches.txt`) compacta datos existentes: resumen de `qp_SP_DetailSyncAttempt.response` + dedupe con contador/fechas, resumen de `qp_SP_DocumentSyncLog.response`, dedupe de `qp_SP_EventLog`, y elimina en lotes las filas de `tabVersion` de `qp_SP_DocumentSyncLine`, `qp_SP_DetailSyncAttempt`, `qp_SP_DocumentSyncLog` y `qp_SP_EventLog`. Tolerante a tablas/columnas ausentes; ejecuta en lotes con commit.
- S7. Doctypes con `modified` actualizado: `qp_SP_DetailSyncAttempt` agrega `attempt_count` (Int, default 1), `first_attempt_date` (Datetime), `fingerprint` (Data); `qp_SP_EventLog` agrega `attempt_count` (Int, default 1), `first_attempt_date` (Datetime); `track_changes: 0` en `qp_SP_DetailSyncAttempt`, `qp_SP_DocumentSyncLog`, `qp_SP_EventLog`. Requiere `bench migrate`.
- S8. Comportamiento funcional intacto: misma secuencia de sync/detalle/eventos, estados, mensajes de error y contratos de callbacks. La simulacion en memoria (`memory_log_sync_attempt`, `memory_create_sync_log`, etc.) refleja el mismo dedupe/resumen. Compatible Python 3.6.

## Tasks

- T1. Nucleo puro `uses_cases/documents/sync_logs.py` (resumen compacto, fingerprint, dedupe, resumen de listado) + tests. Spec: S1,S2,S3,S5. Route: inline. Status: pending.
- T2. Servicios reales + simulacion: `log_sync_attempt` directo sin `line.save`, `create_sync_log` con resumen, `create_sync_line` sin Version innecesaria, `mark_line_completed`/`mark_arrived_final`; `memory_*`; `event_logs.plan_event_log` + `event_notifier._append_log` con contador; tests. Spec: S1,S2,S3,S4,S5,S8. Route: inline. Status: pending.
- T3. Doctypes (campos + modified + track_changes) + patch `compact_documenteme_logs` + `patches.txt` + tests del patch. Spec: S6,S7. Route: inline. Status: pending.
- T4. Verificacion integral (suites relacionadas), verificador independiente (riesgo item 1) y evidencia. Spec: S8. Route: inline + verify. Status: pending.

## Log

- L1 (solicitud original, verbatim): "examina los log en davita.prod hay demasiadoestamos llenando la db con log!\ntendremos q redefinir esto, ejemplo los intentos de comunicar a documenteme en vez de registrar cada linea repetida solo deberiamos guardar una, actualizar la fecha  y poner un contador para saber cuantas veces ha respondido igual.... es una de las ideas"
- L2 (instruccion del usuario, verbatim): "crea una rama nueva apartir de develop-documenteme para esta tarea y procede"
- L3 (diagnostico, evidencia DB davita.prod): DB 7,5 GB; `tabVersion` 3,31 GB; `tabqp_SP_DetailSyncAttempt` 784 MB reportados / 1,23 GB de texto (7.265 filas, 6.614 Success con `response` completo ~191 KB promedio incluyendo `lAttached[].Nvdoc_file` base64 que se decodifica luego a `File`); `tabqp_SP_DocumentSyncLog` 208 MB de `response` en 853 filas (hasta 1,97 MB c/u); `qp_SP_DocumentSyncLine` con `track_changes=1`: 285.751 `Version` en diciembre (~985 MB), 3.208 > 10 KB y max 5,3 MB por serializar la child `sync_attempts` con el response gigante; 23 lineas con 28 intentos Error identicos `"No se encuentran documentos en estado [R]."` (621 filas repetidas); `qp_SP_EventLog` 5.417 filas / 0,6 MB.
- L4 (rama): `fix/documenteme-log-bloat` creada desde `develop-documenteme` en `apps/qp_supplier_front`.
