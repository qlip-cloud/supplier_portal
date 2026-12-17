# Superaprobador por región (documenteme)

Objetivo: extender el superaprobador de documenteme a tipo Administrador/Región, con visibilidad dinámica de facturas PSA por región y asignación a todos los que competan.
Rama: feat/documenteme-superaprobador-regiones. Estrategia de entrega: ask-on-risk. Runner: pytest por archivo.

## Specs

- S1: "si hay mas de un superaprobador q cumpla el rango se le debe mostrar a ambos, actualmente si existe solo uno y agrego otro con una factura ya asignada no se le muestra al nuevo super administrador"
- S2: "debemos incorporar el superaprobador por region / a. como funciona las regiones, cada sede pertenece a una region y cada region puede tener uno o mas gerentes"
- S3: "en el master setup debemos agregar la configuracion de 'Administrador' o por 'Region' / a. el administrador eligue un usuario y puede ver todas las q estan por autorizacion / b. por region, solo puede ver las facturas por autorizacion que pertenece a esa zona, por lo q se elije es la region y se le muestra solamente a los gerentes de esa region"
- S4: "debemos crear un nuevo campo en qp_md_headquarter con el campo de region / debemos crear el doctype region con el nombre de la region, codigo de region y tabla de usuarios para indicar a los gerentes"
- S5: "debemos agregar en la tabla de superaprobador de master setup el campo de tipo de super aprobador y en base al tipo solicitar el usuario o la region / incorporar la logica para solo permitir a los super aprobadores administradores todas las por autorizar y limitar a los gerentes regionales visualizar solo las q competen a su region / cuando se requiera la super aprobacion se debe asignar a los administradores y gerentes regionales q competan"
- S6: "a los gerentes de las regiones involucradas" (factura con varias OC en sedes de regiones distintas).
- S7: "si debe mantenerse" (el gerente regional conserva la restricción de umbrales/límites de la fila).

## Tasks

- [x] T1 (S4) Doctypes `qp_SP_Region` + `qp_SP_RegionUser` y campo `region` en `qp_md_headquarter` (app `qp_middleware`). Route: inline.
- [x] T2 (S3, S5) Campos `tipo`/`region` en `qp_SP_SuperApprover`, validaciones, patch de backfill `tipo=Administrador` y `SUPER_APPROVER_FIELDS`. Route: inline.
- [x] T3 (S2, S4, S6) Adaptador de regiones real/memoria, resolución de región de factura por OC→sede→región (multi-OC = todas las regiones involucradas) y expansión de filas regionales a sus gerentes. Route: inline.
- [x] T4 (S5, S6, S7) Núcleo `super_approval`: elegibilidad por tipo/región + umbrales/límites, clasificación con regiones y asignación a administradores y gerentes que competan. Route: inline.
- [x] T5 (S1, S3, S5) Visibilidad dinámica de facturas `PSA` (admins ven todas; gerentes regionales solo su región) en los filtros compartidos. Route: inline.
- [x] T6 (S1-S7) Tests unitarios y de integración en memoria; correr suites relacionadas. Route: inline.

## Verification

- `pytest qp_supplier_front/tests/test_super_approval_regions.py` → 21 OK.
- `test_super_approval` → 20 OK; `test_documenteme_access` → 32 OK; `test_documenteme_pagination_filters` → 3 OK; `test_pagination_super_approve` → 5 OK.
- `test_approve` → 136 OK; `test_auto_approve` → 38 OK; `test_documenteme_clear_assignment` → 5 OK.
- `test_sim_approve_in_memory` → 5 OK; `test_sim_gp_approve_in_memory` → 1 OK; `test_sim_gp_documenteme_in_memory` → 19 OK; `test_collection_sim_in_memory` → 18 OK; `test_documenteme_simulation_scenarios` → 7 OK; `test_documenteme_runtime` → 10 OK.
- `test_documenteme_export*`, `test_invoice_attachments*`, `test_reject_batch`, `test_timeline`, `test_batch_observations` → OK.
- Fallo preexistente verificado contra `develop-documenteme` en worktree temporal: `test_sim_reject_in_memory.py::test_contado_con_oc_queda_e_y_credito_sin_oc_r` (werkzeug session sin contexto; ajeno a este cambio).
- JSON de doctypes validados con `json.load`.

## Log

- L1: "tenemos que hacer un reajuste en el proceso de super aprobador...
el cliente quiere expardir la funcionabilidad del super aprobador
1.- si hay mas de un superaprobador q cumpla el rango se le debe mostrar a ambos, actualmente si existe solo uno y agrego otro con una factura ya asignada no se le muestra al nuevo super administrador
2.- debemos incorporar el superaprobador por region
 a. como funciona las regiones, cada sede pertenece a una region y cada region puede tener uno o mas gerentes
3.- en el master setup debemos agregar la configuracion de 'Administrador' o por 'Region'
 a. el administrador eligue un usuario y puede ver todas las q estan por autorizacion
 b. por region, solo puede ver las facturas por autorizacion que pertenece a esa zona, por lo q se elije es la region y se le muestra solamente a los gerentes de esa region
debemos crear un nuevo campo en qp_md_headquarter con el campo de region
debemos crear el doctype region con el nombre de la region, codigo de region y tabla de usuarios para indicar a los gerentes
debemos agregar en la tabla de superaprobador de master setup el campo de tipo de super aprobador y en base al tipo solicitar el usuario o la region
incorporar la logica para solo permitir a los super aprobadores administradores todas las por autorizar y limitar a los gerentes regionales visualizar solo las q competen a su region
cuando se requiera la super aprobacion se debe asignar a los administradores y gerentes regionales q competan
analiza este primer contexto"
- L2: Resolución de dudas: multi-OC en regiones distintas → "a los gerentes de las regiones involucradas"; umbrales/límites del gerente regional → "si debe mantenerse".
- L3: Supuestos aceptados: filas existentes migran a `Administrador`; roles con visión total siguen viendo todo; factura PSA sin región solo visible por administradores; doctypes `qp_SP_Region` y `qp_SP_RegionUser`.
- L4: Implementación completa en rama `feat/documenteme-superaprobador-regiones`: nuevos doctypes `qp_SP_Region`/`qp_SP_RegionUser`, campo `region` en `qp_md_headquarter` (repo `qp_middleware`, sin commitear), tipo/region en `qp_SP_SuperApprover` + patch, adaptadores `region_source` real/memoria, `services/invoice_regions.py`, núcleo `super_approval` con regiones y visibilidad dinámica de PSA vía `get_accessible_sync_line_names`. Tests nuevos en `test_super_approval_regions.py` (21). Requiere `bench migrate` en ambos sitios/apps y `bench build` no aplica.
- L5: Commits locales: `0d00a68` (doctypes, config, adaptadores, núcleo y gate) y `64de392` (visibilidad dinámica PSA, callers, tests y documento).
