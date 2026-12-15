# collection: paridad de front con documenteme (filtros, botones y tabla)

Objetivo: alinear el front de facturas de collection (`monitor/collection`) con documenteme en filtros, botones, tabla y paginacion, manteniendo el flujo de cuentas de cobro.
Rama: feat/collection-parity-front (base develop-documenteme). Estrategia de entrega: ask-on-risk. Runner: `/workspace/development/mentum_localhost/env/bin/python -m pytest qp_supplier_front/tests/<archivo> -v` (tests unitarios con frappe mockeado / memoria).

## Specs

- S1 — Filtros con la misma barra y estilos de documenteme (`.dm-toolbar`/`.dm-filter`): NIT (`nvpro_ndoc`), Nombre del proveedor (`nvpro_nomb`, coincidencia contiene), Factura (`nvfac_nume`), Tipo de documento (`nvtip_docu`), Fecha inicio/fin (`nvfac_fech`, maximo hoy y enlace min/max) y Estado (`qp_status` con las mismas etiquetas/estados de documenteme). Deben filtrar en servidor, mantener scroll infinito con paginacion y evitar filas duplicadas.
- S2 — Nombre del proveedor: la tabla y el filtro usan el nombre del proveedor (no el id); en real se resuelve desde `Supplier.supplier_name` con fallback a la cuenta de cobro/`supplier`, y en simulacion desde los datos en memoria. No requiere migracion.
- S3 — Botones de toolbar con el mismo estilo de texto y orden de documenteme: Asignar (si el rol puede reasignar), Rechazar, Aprobar y Actualizar. El boton Actualizar limpia filtros y recarga la lista; la seleccion bloquea aprobar/rechazar cuando incluye facturas `BCC`, igual que documenteme.
- S4 — Asignacion manual de collection: icono de fila y boton de lote abren el modal compartido `assign.html`; el backend `resources/collection_accounts/assign.py` permite listar usuarios, consultar filas y reemplazar `assigned_users` en `qp_SP_PurchaseInvoice` (con permisos de reasignacion, validacion de usuarios y bloqueo de BCC para roles sin vision total; doble camino real/memoria).
- S5 — Tabla principal igual a documenteme: columnas NIT, Proveedor, Tipo Doc., Factura Proveedor, Factura Interna, Fecha, Orden de compra, Recepcion, Subtotal, IVA, Total, Estado y acciones; truncado a 3 elementos con `+N` en OC/Recepcion; `data-row`/`data-state`; estados y clases completos (`PR`, `PSA`, `SR`, `SO`, `FE`, `T`); acciones existentes (observaciones, notificaciones, descarga, asignacion) y `colspan` consistente.
- S6 — Detalle expandido con estructura visual de documenteme: Productos Factura (linea derivada del primer item de la OC/monto cuando collection no tenga lineas), Productos Orden de compra y Productos Recepcion, manteniendo el comportamiento actual de Collection (sin activar seleccion/aplicar recibos en esta fase).
- S7 — Filtros seguros y acotados a collection: `render_more` valida `doctype`/`order_by`, ignora claves no permitidas y fuerza `qp_sync_flow="COLLECTION"` en servidor; mapea `nvfac_esta` a `qp_status` y `nvtip_docu` virtual (F = todas, C/D = vacio); `supplier_id` de la pagina se respeta.
- S8 — Modo simulacion y pruebas: filtros/enriquecimiento/asignacion funcionan con `runtime.resolve().get("data")`; tests nuevos de filtros, enriquecimiento y plantillas; los tests existentes de collection siguen verdes.
- S9 — No-goals de esta fase: no se implementa subida/carga de adjuntos desde el icono de descarga, OC manual, cierre/reapertura externa (`FE`) ni aplicar recepciones desde el banco; no se muestran como funcionales nuevos botones que dependan de esos flujos.

## Tasks

- T1 — Nucleo puro de filtros de collection (`uses_cases/collection_invoices/filters.py`) y resolucion de proveedor/filtros en `render_more`/`index.py`; enriquecimiento `nvpro_nomb`/`ordenes_compra`/`detail_lines`. inline. hecho (9fad6e7).
- T2 — Backend de asignacion manual de collection (`resources/collection_accounts/assign.py`) + flags de rol en context. inline. hecho (9fad6e7).
- T3 — Toolbar/filtros/columnas en `www/monitor/collection/index.html` y `templates/list/purchase_invoice_collection/list.html`. inline. hecho (7c126f6).
- T4 — JS de collection: filtros, scroll infinito/dedupe, seleccion BCC, asignacion, recarga y estados. inline. hecho (7c126f6).
- T5 — Tests nuevos (`test_collection_front_filters.py`, `test_collection_front_templates.py`, `test_collection_assign.py`, `test_collection_render_more.py`) y ajuste de seeds/memoria. inline. hecho (9fad6e7, 7c126f6).
- T6 — Verificacion y cierre: pytest de archivos tocados, `node --check`, smoke de templates, reporte final. inline. hecho.

## Evidencia de verificacion

- `pytest test_collection_front_filters.py test_collection_front_templates.py test_collection_assign.py test_collection_render_more.py`: 28 passed.
- Tests existentes collection/documenteme tocados: `test_collection_invoices_mapping` (14), `test_collection_scenario_in_memory` (3), `test_collection_sim_in_memory` (18), `test_collection_sim_gp_in_memory` (4), `test_collection_gp_approve` (8), `test_documenteme_role_permission` (12), `test_documenteme_clear_assignment` (5), `test_payload_adapter` (6): todos verdes.
- `node --check qp_supplier_front/www/monitor/collection/index.js`: OK.
- `python -m py_compile` de modulos tocados: OK.
- Sin `bench migrate`: no se agregaron campos/doctypes; solo logica y plantillas. Requiere `bench build` por JS/CSS en el sitio.
- RDD assess (`--base-ref develop-documenteme --committed-only --untracked-scope=exclude`, `documents/` preexistente excluido): `risk=medium`, `review_due=false` (`under_budget`).

## Log

### L1 (original)
tenemos un problema con collection vs documenteme, y es q hemos echo cambios en documenteme q no tenemos en collection y el cliente los esta solicitando
tenemos q igualar a collection con documenteme, vamos a empezar con los filtros, los botones y la tabla, debe verse y funcionar igual
realiza el analisis para verificar el impacto,
todo a partir de develop-documenteme

### L2
precede en una nuea rama apartir de develop-documenteme

### Analisis
- Base analizada: `develop-documenteme` (`eebad1d`); rama creada `feat/collection-parity-front`.
- Collection usa `.ci-filter` + `reload` pagina 0; documenteme `.filter-list` + `filter_init` global + `render_pagination`; si collection usa `.filter-list` el handler global rompe la vista (encola `uses_cases.<key>.sync_by_supplier.handler` inexistente). Se mantiene `.ci-filter` y se replica el comportamiento de scroll/dedupe contra `render_more`.
- `qp_SP_PurchaseInvoice` no tiene `nvpro_nomb` ni `nvtip_docu`; se resuelven sin migracion (lookup de Supplier/cuenta de cobro y filtro virtual).
- Se crea funcionalidad de asignacion manual de collection para que el boton/icono funcione igual que documenteme en lugar de quedar como stub.
- Diferidos a fase posterior: carga de adjuntos, OC manual, cierre externo y aplicar recepciones.

### Implementacion
- Filtros: `normalize_filters` fuerza `qp_sync_flow=COLLECTION`, whitelist de claves, mapea `nvfac_esta -> qp_status`, `nvtip_docu` virtual y resuelve `nvpro_nomb` a ids de proveedor. `render_more` valida doctype/order_by y enriquece `nvpro_nomb`, `ordenes_compra`, `detail_lines`, agrupaciones por OC.
- Proveedor: `attach_supplier_info` resuelve `Supplier.supplier_name` en lote con fallback a cuenta de cobro/id; `resolve_supplier_ids_by_name` alimenta el filtro; seeds de simulacion agregan `Supplier` con nombre visible.
- Front: toolbar `.dm-toolbar` con filtros completos y botones de texto; scroll infinito con dedupe por `data-row`; seleccion bloquea aprobar/rechazar con BCC; modal/acciones de asignacion manual; icono condicional por rol; tabla 14 columnas, estados completos, truncado `+N` y detalle con Productos Factura/OC/Recepcion.
- Se evita el paginador global de documenteme en collection via guard en `bindInfiniteScroll` (`data-key=purchase_invoice_collection`).
