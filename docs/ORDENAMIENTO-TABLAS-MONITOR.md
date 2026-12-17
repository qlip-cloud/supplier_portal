# Ordenamiento de tablas de monitoreo

Documento de referencia del ordenamiento server-side implementado en las
tablas de **Monitor Documenteme** y **Monitor Collection**, con el detalle de
la fase 1 (campos directos) y los hallazgos para la fase 2 (campos derivados).

## Fase 1 — implementada

### Comportamiento

- Clic en un encabezado ordenable:
  1. Columna inactiva -> orden ascendente.
  2. Misma columna activa -> orden descendente.
  3. Tercer clic -> vuelve al orden por defecto (`Por defecto`).
- Solo hay una columna activa a la vez. El `<th>` muestra indicador (▲/▼) y
  `aria-sort`; también responde a Enter/Espacio.
- El orden es **server-side** y se mantiene entre páginas (scroll infinito de
  Documenteme y recarga de Collection). Cada cambio vuelve a página 0.
- **Actualizar** resetea el orden a Por defecto.
- Los filtros conservan el orden activo al recargar.
- Orden por defecto (sin columna activa):
  - Documenteme: `creation desc, name desc`.
  - Collection: `registration_date desc, name desc`.
- El backend valida `sort_field`/`sort_dir` con allowlist por doctype
  (`services/table_sorting.py`); un valor inválido cae al orden por defecto.
  La clausula validada agrega desempate por `name` en la misma dirección.

### Columnas ordenables (fase 1)

#### Monitor Documenteme (`qp_SP_DocumentDetail`)

| Columna | Campo |
|---|---|
| NIT | `nvpro_ndoc` |
| Proveedor | `nvpro_nomb` |
| Tipo Doc. | `nvtip_docu` |
| Factura Proveedor | `nvfac_nume` |
| Fecha | `nvfac_fech` |
| Subtotal | `nvfac_stot` |
| IVA | `nvfac_viva` |
| Total | `nvfac_totp` |
| Estado | `nvfac_esta` |

#### Monitor Collection (`qp_SP_PurchaseInvoice`, flujo COLLECTION)

| Columna | Campo |
|---|---|
| NIT | `nvpro_ndoc` |
| Proveedor | `supplier` |
| Factura Interna | `invoice_id` |
| Fecha | `nvfac_fech` |
| Orden de compra | `purchase_order_id` |
| Subtotal | `subtotal` |
| IVA | `tax` |
| Total | `total` |
| Estado | `qp_status` |

### Archivos principales

- `qp_supplier_front/services/table_sorting.py`: allowlist, defaults y armado
  de la clausula `order_by` (núcleo puro, sin Frappe).
- `qp_supplier_front/services/pagination.py`: `get_paginated_filtered` acepta
  `order_by_clause` opcional, manteniendo el comportamiento histórico si no se
  pasa.
- `qp_supplier_front/resources/utils/pagination.py`: `render_pagination` acepta
  `sort_field`/`sort_dir` para `qp_SP_DocumentDetail`.
- `qp_supplier_front/resources/collection_accounts/collection_invoices.py`:
  `render_more` acepta `sort_field`/`sort_dir`.
- `qp_supplier_front/public/js/qp_supplier_front.js`: helper
  `initListSorting` (estado en `data-sort-field`/`data-sort-dir` del tbody) y
  envío de parámetros en la paginación de Documenteme; Actualizar resetea.
- `qp_supplier_front/www/monitor/documenteme/index.{html,js}` y
  `qp_supplier_front/www/monitor/collection/index.{html,js}`: encabezados
  ordenables e integración con la recarga de cada vista.
- `qp_supplier_front/public/css/qp_supplier_front.css`: estilos e indicadores.

No requiere `bench migrate` ni cambios de doctype.

## Fase 2 — pendiente (campos derivados / difíciles)

Hallazgos de la exploración que dejan fuera de fase 1 a las siguientes
columnas:

### 1. Documenteme — Factura Interna

- La columna muestra `factura_interna`/`factura_interna_code`, calculados en
  `services/enrich_document_detail.py::_enrich_factura_interna` a partir de
  `qp_SP_PurchaseInvoiceBC` (`confirmation_id`, `invoice_id`) por
  `purchase_invoice = document.name`.
- No existe campo directo en `qp_SP_DocumentDetail`; ordenarlo requiere
  desnormalizar el dato en el doctype principal (con backfill) o resolver un
  join/subconsulta en SQL, que hoy `get_paginated_filtered` no soporta.

### 2. Recepción (Documenteme y Collection)

- Es una lista calculada desde los `Purchase Receipt` de las OC válidas de la
  factura (`enrich_document_detail`/`attach_reception_info`), con validación de
  proveedor y reglas de banco.
- Puede tener varios valores por fila. Antes de ordenar hay que definir la
  semántica (primer recibo, concatenación, cantidad) y luego desnormalizar o
  resolver un join; no es viable con el paginado actual en memoria.

### 3. Documenteme — Orden de compra mostrada

- `nvfac_orde` es un campo directo, pero la columna muestra `ordenes_compra`,
  que se obtiene de `parse_purchase_orders` y filtra OC válidas del proveedor.
  Con OC inválidas o multi-OC, ordenar por el crudo puede no coincidir con lo
  visible. También aplica la definición de múltiples valores.

### 4. Collection — Fecha mostrada

- La plantilla usa `nvfac_fech or registration_date`. La fase 1 ordena por
  `nvfac_fech` (campo directo); si hay filas sin `nvfac_fech`, el orden puede
  no coincidir con la fecha de respaldo. Para ordenar por el valor mostrado
  haría falta un `COALESCE`/campo persistido o una regla de negocio explícita.

### 5. Columnas categóricas: Estado y Tipo Doc.

- En fase 1 ordenan por el **código almacenado** (`nvfac_esta`, `qp_status`,
  `nvtip_docu`), no por la etiqueta visible ni por un orden de flujo.
- Si el cliente espera agrupar estados en orden operativo (pendientes ->
  proceso -> finales) o alfabéticamente por etiqueta, hay que definir un mapa
  de orden (por ejemplo `CASE`/campo derivado) y su equivalencia en simulación.

### 6. Rendimiento e índices

- `qp_SP_DocumentDetail` solo tiene índice explícito en `document_sync_line`;
  ningún campo visible ordenable de fase 1 está indexado.
- `qp_SP_PurchaseInvoice` tiene `search_index` en `qp_status`, `currency`,
  `nvpro_ndoc` y `nvfac_nume`; el resto de los campos ordenables no.
- Ordenar por columnas no indexadas supone `filesort`/escaneo al paginar en
  volúmenes grandes. Evaluar índices solo según volumen real; cada índice suma
  costo de escritura.
- Cada clic de orden recarga la página 0 y repite el enriquecimiento por fila
  (igual que un filtro).

### 7. Simulación y valores vacíos

- El modo simulación usa `DataFacade`/`MemoryStore._sort_rows`, que ya soporta
  múltiples cláusulas `asc/desc`; los tests cubren el paso por páginas.
- `_order_value` convierte a número los valores numéricos (incluidos strings
  como NIT); en MySQL los campos `Data` ordenan lexicográficamente. Con NIT de
  distinta longitud/ceros a la izquierda el orden puede diferir entre real y
  simulación. Los vacíos también pueden ubicarse distinto según el motor.
- Si se requiere orden numérico real de NIT o trato uniforme de vacíos, hay que
  definirlo y normalizarlo en ambos caminos.

## Estrategia sugerida para fase 2

Si el cliente confirma que necesita ordenar por las columnas derivadas:

1. Definir semántica para columnas multivalor (OC/Recepción) y estados.
2. Desnormalizar en el doctype principal los valores de Factura Interna,
   Recepción (y eventualmente OC mostrada) actualizados en sync/aprobación,
   con campos nuevos, migración y backfill.
3. Recién entonces agregar esos campos a `SORTABLE_FIELDS` y a los encabezados
   de las plantillas.
