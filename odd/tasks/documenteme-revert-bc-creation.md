# Revertir creación BC (BCC → E) — documenteme

Branch: `feat/documenteme-revert-bc-creation` (desde `develop-documenteme`). Delivery: ask-on-risk. Tests: `python -m pytest` (archivo por archivo).

Botón en la vista documenteme (solo `Administrator` / `Administrador Documenteme`) que devuelve una factura `BCC` a `E`. Se revierte tanto el caso "ya existe" (sin creación local) como el creado por nosotros (con PI/PIBC, desvinculándolos). Tras la reversión la factura queda **solo para aprobación o rechazo manual**: el pipeline automático la ignora. El aviso de reversión a BC queda detrás de un puerto listo para inyectar cuando exista el servicio.

## Specs

- **S1**: "debemos agregar un boton que solo el administrador o administrador documenteme pueden ver y usar que devuelva la factura a su estado de E".
- **S2**: "este proceso se debe aplicar tanto para facturas q reportaron ya creadas en bc como las q no".
- **S3**: "si la factura de reversible porq esta como 'ya registrada en bc' y no requiere ninguna accion de notificacion a bc lo hace localmente".
- **S4**: "si la factura esta creada por nosotros y necesita notificarse a bc sobre el reverso, le mostraremos un mensaje al usuario de que esa accion a esa factura no esta disponible en este momento".
- **S5**: "pero internamente debemos dejar todo preparado para cuando tengamos la informacion de bc para revertirla con su servicio, q solo sea inyectar el nuevo servicio".
- **S6**: "al revertir el estado debemos anular la informacion que se derivo de esa creacion inicial. no deberiamos eliminarla pero si deberiamos desvincularla".
- **S7**: "no debemos eliminar toda la traza por lo q se debe guardar en el historial q se revirtio manualmente por x por el motivo x".
- **S8**: "implementa en una rama apartir de develop-documenteme".
- **S9**: "hay un cambio, el cliente quiere q aunq este registrada por nosostros en bc, tambien se revierta" ⇒ S4 queda superseded: el caso creado por nosotros ya no es fail-closed, también se revierte.
- **S10**: "si se revierte esa factura solo puede aprobarse o rechazarse manualmente" ⇒ el pipeline automático (promoción a V, auto-aprobación y auto-rechazo) excluye las revertidas.
- **S11**: "el paso de notificar a bc debe existir aunq ahorita no tengamos el funcionamiento... la funcion de momento solo retorne para q continue el proceso".

## Decisions

- **D1**: roles server-side con `can_see_all_documenteme` (`Administrator` + `Administrador Documenteme`). Sede/Compras no ven ni usan la acción.
- **D2**: solo `BCC` es revertible. `PA/A/R/FE/PR/PSA/SO/SR/E/V` no.
- **D3**: clasificación: `local` = `BCC` sin `qp_SP_PurchaseInvoice` ni `qp_SP_PurchaseInvoiceBC`; `requires_bc` = cualquier artefacto de creación (PI o PIBC), criterio fail-safe ante datos legados.
- **D4** (actualizada por S9/S11): modo `requires_bc` también revierte. El paso de notificación a BC existe como seam (`runtime.resolve()[reversal_notifier_fn]`); el adaptador actual es un placeholder que **solo retorna** y el proceso continúa localmente. El historial deja el aviso a BC como "pendiente". Cuando exista el servicio solo se completa el adaptador.
- **D5**: la reversión local no borra traza: conserva alertas, `qp_SP_EventLog`, `qp_SP_TimelineEntry`, `qp_SP_RequestLog`; limpia solo estado de ejecución (`qp_event_*`, `qp_is_event_completed`) y asignación operativa.
- **D6**: historial: `doc.save()` registra el cambio `BCC → E` (hook `before_save`); se agrega una entrada de historial con el motivo obligatorio y el usuario de sesión.
- **D7**: la desvinculación del caso creado se ejecuta en la reversión: PI `invoice_id`/`confirmation_id` a NULL, PIBC `purchase_invoice` NULL, liberar `Purchase Receipt.qp_invoice`; `persist_invoice` re-bindea al re-crear y `_create_purchase_invoice_bc` re-liga un PIBC desvinculado.
- **D8**: nuevo campo `qp_SP_DocumentDetail.qp_reverted_manual_only` (Check, read-only) ⇒ requiere `bench migrate`; el front requiere `bench build`.
- **D9**: pendiente fuera de alcance: consumo de `qp_SP_Devolution` (NC tipo 5) al revertir; se documenta para la fase del servicio BC.
- **D10**: `qp_reverted_manual_only=1` lo setea la reversión y lo limpia `mark_registered`/`mark_duplicate_registered` al completarse un nuevo intento. Excluido en `get_analysis_candidates`, `get_v_doc_names`, `_filter_registrable` (auto-approve) y `auto_reject.get_candidates`. La aprobación/rechazo manual no se bloquean.

## Tasks

- [x] T1 Núcleo puro (S2, S3, S4, S6, S7) — inline.
- [x] T2 Puerto notificador + stub real/simulado (S4, S5) — inline.
- [x] T3 Endpoint preview + revertir local (S1, S2, S3, S7) — inline.
- [x] T4 Preparación desvinculación + re-bind (S5, S6) — inline.
- [x] T5 Front botón + modal + flag de contexto (S1, S8) — inline.
- [x] T6 Tests (S1-S7) — inline.
- [x] T7 Revertir también el caso creado + solo manual (S9, S10) — inline.

## Log

- **L1**: "el usuario requiere poder hacer esto desde la vista de documenteme Solo Administrador. - este proceso se debe aplicar tanto para facturas q reportaron ya creadas en bc como las q no - aun no hay un servicio disponible en bc, pero re creara un servicios para reversar la creacion de la factura en bc en caso de q si exista. debemos agregar un boton que solo el administrador o administrador documenteme pueden ver y usar que devuelva la factura a su estado de E y notifique a bc (aun no disponible) que la factura volvera a su estado inicial. al revertir el estado debemos anular la informacion que se deribo de esa creacion inicial. no deveriamos eliminarla pero si deberiamos desvincularla. evalua lo q hicimos para devolver la factura a estado E mediante sql para hacerlo ahora desde el front. evalua el impacto de realizar esta actividad tomando en cuenta que debemos hacer el aviso a bc pero a qun no sabemos q enviaremos ni q recibiremos".
- **L2**: "A. Fail-closed pero como lo hariamos, si la factura de reversible porq esta como 'ya registrada en bc' y no requiere ninguna accion de notificacion a bc lo hace localmente. si la factura esta creada por nosotros y necesita notificarse a bc sobre el reverso, le mostraremos un mensaje al usuario de que esa accion a esa factura no esta disponible en este momento, pero internamente debemos dejar todo preparado para cuando tengamos la informacion de bc para revertirla con su servicio, q solo sea inyectar el nuevo servicio".
- **L3**: "solo hay un detalle, en este caso no debemos eliminar toda la traza por lo q se debe guardar en el historial q se revirtio manualmente por x por el motivo x".
- **L4**: "implementa en una rama apartir de develop-documenteme".
- **L5** (implementación): T1-T6 implementadas inline en `feat/documenteme-revert-bc-creation`. Archivos nuevos: `uses_cases/documenteme/revert_creation.py`, `infrastructure/adapters/bc_reversal_adapter.py`, `resources/documenteme/revert_creation.py`, `templates/modal/revert_creation.html`, `tests/test_revert_creation.py`. Modificados: `runtime.py` (puerto `reversal_notifier_fn` real/sim), `_approve_base.py` (re-bind de PI revertida + re-link de PIBC), `pagination.py`, `index.py`, `index.html`, `row.html`, `index.js`.
- **Evidencia**: `test_revert_creation` 17 OK; regresión `test_revert_reject` 22, `test_finalize_external` 26, `test_timeline` 32, `test_approve_base_infra` 32, `test_approve` 136, `test_confirmation_flow_end_to_end` 10, `test_documenteme_clear_assignment` 5, `test_documents_memory` 41, `test_no_receipt_invoice` 14, `test_super_approval` 20, `test_auto_approve` 38, `test_approve_selected_receipts` 7, `test_enrich_document_list` 22, `test_pagination_super_approve` 1 — todos OK. Import real del recurso OK (sin ciclo).
- **Pendiente operativo**: `bench build` (JS). Sin `bench migrate` (no hay campos nuevos). Sin commit (no solicitado); el árbol ya traía WIP no commiteado (batch actions + revertir rechazo), preservado sin tocar.
- **Pendiente fase BC**: completar `bc_reversal_adapter.notify_reversal` con endpoint/payload/normalización; evaluar `qp_SP_Devolution` (NC tipo 5) al ejecutar la desvinculación del caso creado.
- **L6**: "hay un cambio, el cliente quiere q aunq este registrada por nosostros en bc, tambien se revierta".
- **L7**: "si sed revierte esa factura solo puede aprobarse o rechazarse manualmente".
- **L9**: "el paso de notificar a bc debe existir aunq ahorita no tengamos el funcionamiento, asi q lo q podemos hacer es q la funcion de momento solo retorne para q continue el proceso".
- **L10** (implementación S11): `bc_reversal_adapter.notify_reversal` quedó como placeholder que retorna `None`; el endpoint `requires_bc` lo invoca y continúa siempre (desvincula + revierte local). Se quitó el estado `error` que bloqueaba y `bc_notified` de la respuesta.
- **L11**: "devolvi la factura SETT0501448 en davita.qa y me da este error: Error al validar: 'dict' object has no attribute 'strip'".
- **L11 fix**: `_has_creation` pasaba un dict de filtros a `frappe.db.exists(doctype, dict)`, que en la version desplegada trata el dict como `name` y falla con `'dict' object has no attribute 'strip'`. Se cambió a `frappe.db.get_value(PURCHASE_INVOICE_BC, {"purchase_invoice": doc_name}, "name")`. Test de regresión `test_has_creation_usa_get_value_para_el_filtro`. `test_revert_creation` 18 OK. Sin migrate (solo código).
- **L12**: traceback real del error: `approve.validate` → `collect_document_violations` → `get_docs` → `frappe.get_all(filters={"name": ["in", doc_names]})`. `split_approvable` devuelve dicts y `approve.validate` los pasaba tal cual; el filtro `in` intenta `.strip()` sobre un dict. Fix: extraer `approvable_names = [doc.get("name") ...]` y pasar esos nombres a `collect_document_violations` (el front sigue recibiendo `approvable` como dicts para mostrar). Regresión: `tests/test_approve_validate.py` (2 OK). Sin migrate.
- **L8** (implementación T7): el caso `requires_bc` ya no es fail-closed: invoca el notificador, desvincula y revierte localmente (historial deja el aviso BC como pendiente). Se agregó `qp_reverted_manual_only` al doctype + `is_manual_only()` en el núcleo; se excluye en `get_analysis_candidates`, `get_v_doc_names`, `_filter_registrable` y `auto_reject.get_candidates`. `mark_registered`/`mark_duplicate_registered` limpian el flag al completar un intento. Front: el modal abre para ambos modos y muestra el aviso de BC pendiente.
- **Evidencia T7/S11**: `test_revert_creation` 17 OK; regresión `test_approve_base_infra` 32, `test_confirmation_flow_end_to_end` 10, `test_documenteme_clear_assignment` 5, `test_auto_approve` 38, `test_auto_reject` 67, `test_approve` 136, `test_documents_memory` 41, `test_sim_approve_in_memory` 5, `test_approve_base_simulation` 5 — OK. `test_sim_auto_approve_in_memory` falla por un fixture preexistente (`no object bound to session`) también en el commit base; no es regresión.
- **Operativo T7**: `bench --site <sitio> migrate` (campo nuevo) + `bench build` (front). Sin commit (no solicitado).
