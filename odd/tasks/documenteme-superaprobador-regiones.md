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
- S8: "crea a las regiones y la vinculacion con las sedes con esta tabla": crear las 5 regiones (ORION/Orión, KAIROS/Kairos, KAIZEN/Kaizen, DIMEX/Dimex, PIVOT/Pivot) y asignar `qp_md_headquarter.region` según los códigos 101-147 de la tabla entregada; la sede 147 (DAVITA REPUESTOS CHAPINERO) no existía y se crea. Los gerentes de región quedan vacíos/configurables. Revisado: "estas regiones son para un servidor no para todos asi q elimina el parche" → los datos quedan solo aplicados en `davita.qa`; sin patch de seed en código.

## Tasks

- [x] T1 (S4) Doctypes `qp_SP_Region` + `qp_SP_RegionUser` y campo `region` en `qp_md_headquarter` (app `qp_middleware`). Route: inline.
- [x] T2 (S3, S5) Campos `tipo`/`region` en `qp_SP_SuperApprover`, validaciones, patch de backfill `tipo=Administrador` y `SUPER_APPROVER_FIELDS`. Route: inline.
- [x] T3 (S2, S4, S6) Adaptador de regiones real/memoria, resolución de región de factura por OC→sede→región (multi-OC = todas las regiones involucradas) y expansión de filas regionales a sus gerentes. Route: inline.
- [x] T4 (S5, S6, S7) Núcleo `super_approval`: elegibilidad por tipo/región + umbrales/límites, clasificación con regiones y asignación a administradores y gerentes que competan. Route: inline.
- [x] T5 (S1, S3, S5) Visibilidad dinámica de facturas `PSA` (admins ven todas; gerentes regionales solo su región) en los filtros compartidos. Route: inline.
- [x] T6 (S1-S7) Tests unitarios y de integración en memoria; correr suites relacionadas. Route: inline.
- [x] T7 (S8) Regiones + `qp_md_headquarter.region` aplicadas solo en `davita.qa` (patch `seed_regions_and_sedes` eliminado del código por pedido: son datos de un servidor, no para todos). Route: inline.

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
- L6: "crea a las regiones y la vinculacion con las sedes con esta tabla
101	DAVITA BOGOTA AUTOPISTA NORTE	Orión
102	DAVITA BARRANQUILLA	Kairos
103	DAVITA MEDELLIN BOSTON	Kaizen
104	DAVITA BUCARAMANGA	Pivot
105	DAVITA CALI SUR	Dimex
106	DAVITA CALI CKD COLSEGUROS	Dimex
107	DAVITA CALI NORTE	Dimex
108	DAVITA CALI PD	Dimex
109	DAVITA CALI RIO CAUCA	Dimex
110	DAVITA CARTAGENA	Kairos
111	DAVITA BOGOTA CHAPINERO	Pivot
112	DAVITA CORDIALIDAD	Kairos
113	DAVITA CUCUTA	Pivot
114	DAVITA DOSQUEBRADAS	Dimex
115	DAVITA ESPINAL	Orión
116	DAVITA FLORENCIA	Orión
117	DAVITA GUACARI	Kaizen
119	DAVITA MEDELLIN LA MARIA	kaizen
120	DAVITA MAGANGUE	Kairos
121	DAVITA MANIZALES CRUZ ROJA	Dimex
122	DAVITA MEDELLIN ALMACENTRO	Kaizen
123	DAVITA MEDELLIN PD SAN DIEGO	Kaizen
124	DAVITA MEDELLIN CKD SAN DIEGO	Kaizen
125	DAVITA MONTELIBANO	Kaizen
126	DAVITA MONTERIA	Kaizen
127	DAVITA NEIVA	Dimex
128	DAVITA POPAYAN SANTA CLARA	Dimex
129	DAVITA RIOHACHA	Pivot
130	DAVITA BOGOTA SAN CARLOS	Orion
131	DAVITA BOGOTA SANTA MARIA DEL LAGO	Orion
132	DAVITA SANTA MARTA	Kairos
133	DAVITA SINCELEJO	Kaizen
134	DAVITA SINU	Kaizen
135	DAVITA SOLEDAD	Kairos
136	DAVITA VILLAVICENCIO	Orión
137	DAVITA ZIPAQUIRA	Orión
138	DAVITA TURBACO	Kairos
139	DAVITA BOGOTA SUBA	Orion
140	DAVITA CAUCASIA	Kaizen
141	DAVITA CIENAGA	Kairos
142	DAVITA FACATATIVA	Orión
143	DAVITA GRANADA	Orion
144	DAVITA SABANALARGA	Kairos
145	DAVITA SAN MARCOS	Kaizen
146	DAVITA COATI	Orión
147	DAVITA REPUESTOS CHAPINERO	Pivot"
- L7: `seed_regions_and_sedes` aplicado en `davita.qa` (commit `972638d`): 5 regiones creadas (`ORION`, `KAIROS`, `KAIZEN`, `DIMEX`, `PIVOT`), 46 sedes vinculadas (101-117, 119-147), sede 147 creada; sede 118 queda sin region porque no esta en la tabla. Gerentes de region vacios. La tabla `qp_SP_Region`/`qp_SP_RegionUser` y la columna `region` ya existen en la DB del sitio.
- L8: Prueba en vivo preparada en `davita.qa`: gerentes `ORION=ruthtorin123@yopmail.com`, `KAIROS=rafael@yopmail.com`; superaprobadores `testdavita@yopmail.com` (Administrador, sin limite), `ORION` (umbral 1000/10%, limite 500000/100%), `KAIROS` (umbral 1000/10%, limite 500000/100%). Candidatas V con recepciones aplicadas: `SETT0501221` KAIROS (dif 50000/50%), `SETT0501211` ORION (dif 200000/25%), `SETT0501226` multi-OC ORION+KAIROS (POs 48760/48891, dif 59786/42.77%). PSA previa `SETT0501443` KAIROS sin asignacion para visibilidad dinamica. `SETT0501278` ORION aprobada en vivo como Administrator: paso a PSA, `pending_super` con diff 19625/24.65%, asignada a `testdavita` y `ruthtorin123`. Verificada visibilidad: admin ve todas las PSA; `ruthtorin123` solo ORION; `rafael` solo KAIROS; filtros restringidos por rol Sede devuelven los sync lines correctos. No se ejecuto aprobacion final de superaprobador (evita envio real a BC).
- L9: "ok esta correcto, pero primero 1.- estas regiones son para un servidor no para todos asi q elimina el parche 2.- este feat va de la mano con feat/documenteme-approval-margin valida q se acoplan correctamente". Se elimina el patch de seed del codigo (commit `db748d0`); los datos ya aplicados quedan solo en `davita.qa`.
- L10: Integracion con `feat/documenteme-approval-margin` validada en merge commit `83199be`: conflictos resueltos en `qp_sp_mastersetup.json` (modified), `_approve_base.approve_documents_core` (pasa `margin_fn` y `get_invoice_regions_fn`) y `approve.py::approve_documents` (recibe ambos). `RealMasterSetupSource` expone `approval_margin` + `super_approvers` expandido; simulacion tambien. Se agregan 2 tests de integracion en `test_super_approval_regions.py` (margen valida y super gate delega por umbral; sin super si no alcanza). La superaprobacion mantiene calculo de diferencia cruda (S10 de `documenteme-margen-aprobacion-configurable.md`). En `davita.qa` se refresco metadata de `qp_SP_MasterSetup`: `approval_margin` lee enabled=true/5% y `super_approvers` lee las 3 filas por tipo/region. Suites: `test_super_approval_regions` 23 OK, `test_approval_margin` 40 OK, `test_super_approval` 20 OK, `test_approve` 136 OK, `test_auto_approve` 38 OK, `test_documenteme_access` 32 OK, `test_documenteme_runtime` 10 OK, simulacion/memoria y rechazo OK.
