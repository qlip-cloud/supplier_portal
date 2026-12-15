# ordenamiento-tablas-monitor

Objetivo: permitir ordenar por columnas las tablas de Monitor Documenteme y Monitor Collection (ascendente/descendente/por defecto) de forma server-side y paginada, implementando primero los campos directos (fase 1) y dejando documentados los hallazgos de los campos derivados para fase 2.

Branch: `feat/monitor-table-sorting` (creada desde `develop-documenteme`, commit base `1e3df7b`).
Delivery: work-unit commits en la feature branch. Tests: `/workspace/development/mentum_localhost/env/bin/python -m pytest <archivo> -q`.

## Specs

- S1. En Monitor Documenteme (`qp_SP_DocumentDetail`) se puede ordenar server-side por los campos directos: NIT (`nvpro_ndoc`), Proveedor (`nvpro_nomb`), Tipo Doc. (`nvtip_docu`), Factura Proveedor (`nvfac_nume`), Fecha (`nvfac_fech`), Subtotal (`nvfac_stot`), IVA (`nvfac_viva`), Total (`nvfac_totp`) y Estado (`nvfac_esta`).
- S2. En Monitor Collection (`qp_SP_PurchaseInvoice`, flujo COLLECTION) se puede ordenar server-side por los campos directos: NIT (`nvpro_ndoc`), Proveedor (`supplier`), Factura Interna (`invoice_id`), Fecha (`nvfac_fech`), Orden de compra (`purchase_order_id`), Subtotal (`subtotal`), IVA (`tax`), Total (`total`) y Estado (`qp_status`).
- S3. Interacción de encabezados: clic en una columna inactiva ordena `asc`; clic en la misma columna activa pasa a `desc`; tercer clic vuelve al orden por defecto actual (`creation desc, name desc` en Documenteme; `registration_date desc, name desc` en Collection). Solo hay una columna activa a la vez y se muestra indicador visual/`aria-sort`.
- S4. El botón Actualizar resetea el orden a Por defecto. Los filtros conservan el orden activo al recargar. Un cambio de orden recarga desde la página 0 y el orden se mantiene en la paginación/scroll siguiente.
- S5. El backend valida `sort_field` y `sort_dir` contra una allowlist por doctype en `render_pagination` (Documenteme) y `collection_invoices.render_more`; valores inválidos vuelven al orden por defecto. El `order_by` resultante incluye desempate determinístico por `name` en la misma dirección.
- S6. Los campos derivados no entran en fase 1 (Factura Interna de Documenteme, Recepción en ambas vistas, Orden de compra mostrada en Documenteme, coalesce de Fecha en Collection) y los hallazgos quedan documentados en `docs/ORDENAMIENTO-TABLAS-MONITOR.md` para la fase 2.
- S7. No se rompe la compatibilidad: llamadas existentes de paginación sin parámetros de orden conservan su comportamiento; `render_row`/detalle no cambian; el modo simulación usa el mismo `order_by`; código compatible con Python 3.6; no requiere migración de base de datos.

## Tasks

- T1. Núcleo puro de ordenamiento + integración en paginación/endpoints + tests. Spec: S1-S5,S7. Route: inline. Status: done (commit `9f0697b`).
- T2. Encabezados ordenables, estado JS en ambas vistas, reset en Actualizar, estilos + documentación de fases/hallazgos. Spec: S3-S4,S6. Route: inline. Status: done (commit `a7120ea`).
- T3. Verificación, revisión de diff y commits. Spec: S1-S7. Route: inline. Status: done.

## Log

- L1 (solicitud original, verbatim): "el usuario quiere poder organizar la informacio de si tabla es decir si doy click al titulo de nit se debe organizar la informacion de la tabla por nit de forma ascendente si la vuelve a clicar de forma desendente y si vuelve a clicar se elimina la organizacion analiza el impacto de este requerimiento para realizar en analisis de implementacion"
- L2 (decisiones del usuario, verbatim): "Decisión a validar: ¿Actualizar también resetea el orden a Por defecto? si\n Semántica del dato NIT: no es solo por nit, tenemos q permitir q ordene por cualquier campo de la tabla"
- L3 (requerimiento del cliente, verbatim): "dame cuales campos serian ideales para el ordenado el cliente nos indico esto\n\"Solicito poder organizar la información de los siguientes campos sea ascenderte o descendente o por estados, o valor\""
- L4 (instruccion de fases, verbatim): "vamos a hacerlo por fase, deja constancia de q lo haremos primero con los faciles, y despues los dificiles indicando los hallasgos, procede en una rama nueva a partir de develop"
- L5 (exploracion): la rama local `develop` (`4b3fadd`) no contiene `qp_supplier_front/www/monitor/documenteme` ni `collection`; esas vistas viven en `develop-documenteme` (276 commits adelante). La rama nueva se crea desde `develop-documenteme` (`1e3df7b`). El worktree con cambios previos sin commitear queda intacto en el checkout original.
- L6 (decision de fases): fase 1 implementada solo con campos directos; los derivados quedan para fase 2 documentados en `docs/ORDENAMIENTO-TABLAS-MONITOR.md` con hallazgos: Factura Interna de Documenteme sale de `qp_SP_PurchaseInvoiceBC`; Recepcion se calcula desde recibos por OC (multivalor); OC de Documenteme muestra lista validada distinta de `nvfac_orde`; Fecha de Collection usa `nvfac_fech or registration_date`; Estado/Tipo Doc ordenan por codigo; indices insuficientes para filesort en volumen alto; `MemoryStore` convierte strings numericos a numero y puede diferir del orden lexicografico de MySQL en NIT de distinta longitud/vacios. Los campos derivados se implementarian desnormalizando en el doctype principal (campos + migracion + backfill).
- L7 (verificacion T1): `pytest test_table_sorting.py test_pagination_sorting.py test_pagination_super_approve.py test_sim_view_in_memory.py` -> 22 passed. Regresion: `pytest test_collection_invoices_mapping.py test_simulation_store.py test_collection_scenario_in_memory.py test_documenteme_runtime.py` -> 62 passed.
- L8 (verificacion T2/T3): `node --check` OK en `public/js/qp_supplier_front.js`, `monitor/documenteme/index.js` y `monitor/collection/index.js`; `git diff --check` sin errores. Commits: `9f0697b` (backend+tests), `a7120ea` (frontend+docs+ficha). No requiere migracion; no se tocaron datos ni doctypes.
