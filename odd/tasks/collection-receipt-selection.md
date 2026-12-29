# collection: seleccion/deseleccion manual de recibos (banco) en /monitor/collection

Objetivo: habilitar en cuentas de cobro (collection) la seleccion/deseleccion manual de recepciones del banco (Aplicar/Actualizar) como en documenteme, incluyendo la pre-validacion de seleccion y la liberacion al rechazar.
Rama: feat/collection-receipt-selection (base develop-documenteme). Runner: `/workspace/development/mentum_localhost/env/bin/python -m pytest qp_supplier_front/tests/<archivo> -v` (tests unitarios/memoria con frappe mockeado; correr archivo por archivo).

## Specs

- S1 — El detalle de una factura de collection en estados no definitivos muestra los recibos de su OC con checkbox seleccionable/deseleccionable (recibos tomados por otra factura no seleccionables), y el resumen/boton Aplicar (o Actualizar si ya hay aplicados) con suma y clasificacion.
- S2 — Endpoint de aplicacion `resources/collection_accounts/receipt_selection.py` (`get_bank`, `apply`) reutiliza el nucleo puro `uses_cases/documenteme/receipt_selection.py`, permite aplicar/liberar recibos (incluido liberar todos), rechaza estados definitivos, permisos y conflictos de concurrencia (409).
- S3 — La aprobacion manual de collection usa las recepciones aplicadas (`selected_receipts`) en el core compartido; en credito con OC y recibos disponibles exige recibos aplicados (caso relajado: una sola recepcion y una sola factura activa en la OC se auto-aplica); la seleccion parcial/excedida es advertencia forceable y exceso/definitivo bloquean segun core.
- S4 — La pre-validacion `validate` de collection reporta violaciones de seleccion (bloqueo duro vs advertencia forceable) y el front respeta `blocking` sin permitir confirmar.
- S5 — El rechazo de una factura de collection libera los recibos reclamados por esa factura (real y memoria).
- S6 — Modo simulador: runtime de collection expone banco/claim/release en memoria y los flujos anteriores siguen funcionando; tests nuevos cubren aplicar/liberar, aprobacion con seleccion y rechazo liberando.
- S7 — Sin cambios de doctypes/migrate; requiere `bench build` por JS/template. La seleccion de filas de facturas de la lista se mantiene igual.

## Tasks

- T1 — Backend runtime/endpoint receipt_selection collection (real+memoria). inline. hecho.
- T2 — Aprobacion/validacion/rechazo en _collection_invoice_base + uses_cases approve. inline. hecho.
- T3 — Enriquecimiento/template de banco (checkboxes/summary/data-claimed/definitivo). inline. hecho.
- T4 — Front JS (Aplicar/Actualizar, blocking, refresh fila con render_row). inline. hecho.
- T5 — Tests y verificacion. inline. hecho.

## Log

### L1
has una evaluacion en cuentas de cobro que se requiere para q se pueda seleccionar o deseleccionar facturas como lo hacemos en documenteme

### L2
nop, el /monitor/collection no se puede seleccionar y deseleccionar los recibos

### L3
aplicalo en una rama nueva a partir de develop-documenteme

### Decisiones
- Base develop-documenteme (no incluye el toggle Aplicar/Actualizar de documenteme ni margen configurable): se implementa en collection la seleccion + deseleccion completa (Aplicar/Actualizar y liberar todo) reutilizando el core puro que ya soporta release_all.
- Se adopta paridad documenteme: la aprobacion manual usa recibos aplicados; sin recibos aplicados y con recibos disponibles bloquea ("debe seleccionar y aplicar") salvo el caso relajado.

### Evidencia de verificacion
- `pytest test_collection_receipt_selection.py`: 20 passed.
- Tests collection relacionados (archivo por archivo): `test_collection_front_templates` (10), `test_collection_sim_gp_in_memory` (4), `test_collection_sim_in_memory` (18), `test_collection_scenario_in_memory` (3), `test_collection_front_filters` (13), `test_collection_gp_approve` (8), `test_payload_adapter` (6), `test_collection_assign` (5), `test_collection_render_more` (6), `test_collection_attachments` (7), `test_collection_export` (8), `test_collection_export_rows` (5), `test_collection_sorting` (3), `test_collection_toolbar` (3), `test_collection_invoices_mapping` (14): todos verdes.
- `node --check qp_supplier_front/www/monitor/collection/index.js`: OK.
- `python -m py_compile` de modulos tocados: OK.
- Sin `bench migrate` (se reutiliza `Purchase Receipt.qp_invoice`); requiere `bench build` por JS/template.
