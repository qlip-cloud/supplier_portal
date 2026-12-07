# Asignación al usuario de la OC (documenteme — `is_oc_user` / `qp_user_id`)

Branch: `develop-documenteme`. Delivery: ask-on-risk. Tests: `python -m unittest` (archivo por archivo).

## Objetivo

Permitir que una factura documenteme se asigne al usuario indicado por la orden de compra
(`Purchase Order.qp_user_id` homologado a un correo) cuando la configuración de asignación
marcada con `is_oc_user` lo indique. Si no hay usuario homologado, se asignan los usuarios
configurados y se deja una alerta `ErrorUrgente`. Se mantiene la jerarquía
específica → general (sede, luego oc_type) → global.

## Specs

- **S1**: "el usuario quiero poder definir casos puntuales donde la asignacion del usuario venga definido en la orden en los campos creado qp_user_id y el nombre con qp_user_fullname".
- **S2**: "vamos a agregar un check en el assignerconfig para identificar estos casos is_oc_user".
- **S3**: "si esa configuracion tiene el check is_oc_user true significa que se le asignara al usuario que diga la orden".
- **S4**: "si la orden no indica el usuario se le asigna a los usuarios de la configuracion segun las reglas definidas".
- **S5**: "si la oc indica sede 100 octype 03, pero esta no esta configurada, verificaremos el fallback 100 sin octype y sera el mismo caso".
- **S6**: "el qp_user_id es un identificador de usuario no un correo, por lo q tendremos q crear una tabla de homologacion donde indicaremos q correo le pertenece a los usuarios".
- **S7**: "sino esta configurado se le asigna a los configurados con una alerta indicando q no se asigno al usuario de la oc por no estar homologado".
- **S8**: Jerarquía estricta: específica `(sede X, oc_type Y)` → general A `(sede X, oc_type vacío/No aplica)` → general B `(sede vacío/No aplica, oc_type Y)` → global `(vacío/No aplica, vacío/No aplica)`. Se corta en el primer nivel que tenga fila; no se suman niveles. Sede tiene prioridad sobre oc_type dentro de general.
- **S9**: La jerarquía estricta reemplaza la suma actual de específica + genérica para no inventariable; confirmado.
- **S10**: General aplica también a OC inventariables (hoy solo matchea el par exacto); confirmado.
- **S11**: `is_oc_user=true` + usuario de OC homologado → se asigna **solo** ese usuario.
- **S12**: `is_oc_user=true` + usuario de OC no homologado → se asignan los configurados del nivel + `ErrorUrgente`. Si el nivel no tiene configurados, no se baja al siguiente nivel: `ErrorUrgente` de configuración y no se asigna.
- **S13**: Si el nivel existe pero no tiene usuarios configurados es error de configuración: no se asigna y se alerta, aunque la OC no traiga usuario (salvo que `is_oc_user=true` y el usuario de la OC esté homologado, en cuyo caso se asigna).
- **S14**: Si no existe fila en ningún nivel: no se asigna y no se alerta.
- **S15**: Varias filas en el mismo nivel con `is_oc_user` distinto: basta que una tenga `true`.
- **S16**: Dos alertas separadas y deduplicadas (por mensaje abierto): no homologado y fila sin usuarios configurados. Ambas `ErrorUrgente`.
- **S17**: Aplica a inventariables y no inventariables, crédito y contado con OC, respetando `invoice_type`. Collection queda fuera por ahora.
- **S18**: Multi-OC: se resuelve cada OC válida y se unen todos los usuarios indicados.
- **S19**: Homologación 1:1: `qp_user_id` → un correo (Data; puede no estar registrado como `User`). Si el correo no está registrado o el `User` está deshabilitado, se asignan los configurados y la alerta usa `qp_user_fullname` de la OC para mostrar el nombre.

## Decisiones

- **D1**: La jerarquía y `is_oc_user` viven en un camino nuevo de documenteme; el `resolve_assignee_emails` actual queda para collection (comportamiento actual).
- **D2**: Tabla propuesta: `qp_SP_OCUserHomologation` (`user_id` Data único + `user` Link User).
- **D3**: El nivel seleccionado se filtra primero por `invoice_type`; una fila de otro tipo de factura cuenta como inexistente para esa factura.
- **D4**: El usuario de la OC homologado no se filtra por `receipt_preference`; los configurados sí.
- **D5**: Se actualiza `reassign_to_oc_group` para que el usuario de la OC cuente al decidir si limpia la asignación previa.
- **D6**: Las alertas se insertan con dedupe por `alert_message` + `status='Abierta'`.

## Tasks

- **T1** (S8-S12, S15): Núcleo puro `resolve_assignment` + jerarquía estricta + `is_oc_user`; tests del núcleo. Route: inline. Status: done.
- **T2** (S11-S14, S16, S18): `auto_assign` core con usuario de OC, alertas y multi-OC; tests de orquestación. Route: inline. Status: done.
- **T3** (S1, S3, S5, S17): `get_oc_context` con `qp_user_id`/`qp_user_fullname`, `get_assignment_plan`, `run_auto_assign` cableado; tests de infra. Route: inline. Status: done.
- **T4** (S6, S7, S19): Doctype `qp_SP_OCUserHomologation` + lookup; tests. Route: inline. Status: done.
- **T5** (S2, S13, S16): `is_oc_user` en `qp_SP_AssignmentConfig`, `validate()` para fila general, alertas deduplicadas; tests. Route: inline. Status: done.
- **T6** (D5): `reassign_to_oc_group` con usuario de OC; tests. Route: inline. Status: done.
- **T7** (S17, D1): Simulación (`assign_memory`; collection sin cambios) y tests de simulación. Route: inline. Status: done.
- **T8**: Documentación (`docs/ASIGNACION-AUTOMATICA-DOCUMENTEME.md`, skill `documenteme` y `AGENTS.md`). Route: inline. Status: done. Nota: `docs/`, `.opencode/` y `AGENTS.md` están en `.gitignore`; las actualizaciones quedan locales.

## Verification

- `python -m unittest qp_supplier_front.tests.test_auto_assign` → 78 OK.
- `python -m unittest qp_supplier_front.tests.test_auto_assign_infra` → 50 OK.
- `python -m unittest qp_supplier_front.tests.test_auto_assign_order_user` → 11 OK.
- `python -m unittest qp_supplier_front.tests.test_assignment_config_invoice_type` → 9 OK (bench env).
- `python -m unittest qp_supplier_front.tests.test_auto_assign_config_cache` → 10 OK.
- `python -m unittest qp_supplier_front.tests.test_auto_assign_receipt_preference` → 13 OK.
- `python -m unittest qp_supplier_front.tests.test_sim_assign_in_memory` → 21 OK (bench env).
- `python -m unittest qp_supplier_front.tests.test_documenteme_assign` → 7 OK.
- `python -m unittest qp_supplier_front.tests.test_documenteme_assign_infra` → 24 OK.
- `python -m unittest qp_supplier_front.tests.test_manual_purchase_order` → 30 OK.
- `python -m unittest qp_supplier_front.tests.test_documenteme_clear_assignment` → 5 OK.
- `python -m unittest qp_supplier_front.tests.test_assignment_clear_final_states` → 9 OK.
- `python -m unittest qp_supplier_front.tests.test_collection_sim_in_memory` → 18 OK.
- `python -m unittest qp_supplier_front.tests.test_collection_scenario_in_memory` → 3 OK.
- Known environmental failure (pre-existing, unrelated): `test_sim_reject_in_memory::test_contado_con_oc_queda_e_y_credito_sin_oc_r` under plain unittest lacks a Frappe request session (`frappe.session`).
- Independent verifier: no blockers. Advisories fixed: alert dedupe compares the sanitized message; a level with configured users filtered by `receipt_preference` no longer emits the false "no users configured" alert; module docstring updated.
- `gentle-ai review assess --base-ref HEAD~1 --committed-only` → `risk: medium`, `review_due: false` (`under_budget`). No native review started.

## Log

- **L1**: "analicemos este nuevo requerimiento para la asignacion de usuarios
el usuario quiero poder definir casos puntuales donde la asignacion del usuario venga definido en la orden en los campos creado qp_user_id y el nombre con qp_user_fullname
vamos a agregar un check en el assignerconfig para identificar estos casos is_oc_user
nos basaremos en el uso actual si llega una oc con sede 100 y octype 13 al buscar a quien asignar si esa configuracion tiene el check is_oc_user true significa que se le asignara al usuario que diga la orden
si la orden no indica el usuario se le asigna a los usuarios de la configuracion segun las reglas definidas
si la oc indica sede 100 octype 03, pero esta no esta configurada, verificaremos el fallback 100 sin octype y sera el mismo caso, si tiene el check se le envia al usuario de la oc, sino tiene usuario la oc se le envia a los configurados
el qp_user_id es un identificador de usuario no un correo, por lo q tendremos q crear una tabla de homologacion donde indicaremos q correo le pertenecec a los usuarios, sino esta configurado se le asigna a los configurados con una alerta indicando q no se asigno al usuario de la oc por no estar homologado
importantisimo
la configuracion fallback sin octype solo aplica cuando no exista la configuracion espefifica (ya hicimos un trabajo para esto)
analiza el requerimiento, valida lo existente, pregunta lo q no entiendas y detecta flujos no previstos".
- **L2**: Jerarquía confirmada: "especifica: sede x octype y / generica: sede x octype vacio o no aplica o sede vacio o no aplica octype y / global: sede vacio o no aplica octype vacio o no aplica"; "deberiamos poder ir de lo especifico antes de llegar a lo global".
- **L3**: "es correcto" (elimina la suma específica+genérica); "confirmado" (general aplica a inventariables).
- **L4**: "Opción 2: que una tenga prioridad sobre la otra. sede tiene prioridad sobre octype".
- **L5**: "dos alertas separadas"; contado "es para ambas ... si la oc de contado tiene usuario se asigna al usuario, sino q siga las reglas para contado"; alerta "ErrorUrgente basta que una tenga true".
- **L6**: "procede".
- **L7**: Implementación. Núcleo `resolve_assignment` con jerarquía estricta; `auto_assign` acepta `resolve_assignment_fn`/`resolve_oc_user_fn`/`add_alert_fn`; infra `get_assignment_plan`, `resolve_oc_user_email`, `add_assignment_alert`; doctype `qp_SP_OCUserHomologation`; `is_oc_user` en `qp_SP_AssignmentConfig`; `validate()` permite fila general por sede y elimina la exigencia de sede en inventariables; `reassign_to_oc_group` considera al usuario de la OC; simulación `assign_memory` actualizada; collection queda con el camino legacy. Evidencia en `## Verification`.
- **L8**: "el nombre q te da la oc para el usuario es por si el correo no esta registrado en usuario puedas mostrar el nombre". `qp_SP_OCUserHomologation.user` pasa de Link a Data (correo); `resolve_oc_user` devuelve `homologated`/`registered`/`enabled`; si el correo no está registrado o el `User` está deshabilitado se asignan los configurados y la alerta muestra `qp_user_fullname` + el correo. Migrate aplicado en `davita.qa`.
