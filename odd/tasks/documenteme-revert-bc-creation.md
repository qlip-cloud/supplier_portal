# Revertir creación BC (BCC → E) — documenteme

Branch: `feat/documenteme-revert-bc-creation` (desde `develop-documenteme`). Delivery: ask-on-risk. Tests: `python -m pytest` (archivo por archivo).

Botón en la vista documenteme (solo `Administrator` / `Administrador Documenteme`) que devuelve una factura `BCC` a `E`. Si la factura no tiene creación local en BC (solo el "ya existe" reportado por BC), se revierte localmente. Si fue creada por nosotros, la acción queda fail-closed hasta que BC exponga el servicio de reversión; el puerto queda listo para inyectarlo.

## Specs

- **S1**: "debemos agregar un boton que solo el administrador o administrador documenteme pueden ver y usar que devuelva la factura a su estado de E".
- **S2**: "este proceso se debe aplicar tanto para facturas q reportaron ya creadas en bc como las q no".
- **S3**: "si la factura de reversible porq esta como 'ya registrada en bc' y no requiere ninguna accion de notificacion a bc lo hace localmente".
- **S4**: "si la factura esta creada por nosotros y necesita notificarse a bc sobre el reverso, le mostraremos un mensaje al usuario de que esa accion a esa factura no esta disponible en este momento".
- **S5**: "pero internamente debemos dejar todo preparado para cuando tengamos la informacion de bc para revertirla con su servicio, q solo sea inyectar el nuevo servicio".
- **S6**: "al revertir el estado debemos anular la informacion que se derivo de esa creacion inicial. no deberiamos eliminarla pero si deberiamos desvincularla".
- **S7**: "no debemos eliminar toda la traza por lo q se debe guardar en el historial q se revirtio manualmente por x por el motivo x".
- **S8**: "implementa en una rama apartir de develop-documenteme".

## Decisions

- **D1**: roles server-side con `can_see_all_documenteme` (`Administrator` + `Administrador Documenteme`). Sede/Compras no ven ni usan la acción.
- **D2**: solo `BCC` es revertible. `PA/A/R/FE/PR/PSA/SO/SR/E/V` no.
- **D3**: clasificación: `local` = `BCC` sin `qp_SP_PurchaseInvoice` ni `qp_SP_PurchaseInvoiceBC`; `requires_bc` = cualquier artefacto de creación (PI o PIBC), criterio fail-safe ante datos legados.
- **D4**: modo `requires_bc` no modifica nada (`fail-closed`). El notificador vive en `runtime.resolve()[reversal_notifier_fn]`; hoy el adaptador devuelve `unavailable`.
- **D5**: la reversión local no borra traza: conserva alertas, `qp_SP_EventLog`, `qp_SP_TimelineEntry`, `qp_SP_RequestLog`; limpia solo estado de ejecución (`qp_event_*`, `qp_is_event_completed`) y asignación operativa.
- **D6**: historial: `doc.save()` registra el cambio `BCC → E` (hook `before_save`); se agrega una entrada de historial con el motivo obligatorio y el usuario de sesión.
- **D7**: preparado para `requires_bc` (dormido): PI `invoice_id`/`confirmation_id` a NULL, PIBC `purchase_invoice` NULL, liberar `Purchase Receipt.qp_invoice`; `persist_invoice` re-bindea al re-crear y `_create_purchase_invoice_bc` re-liga un PIBC desvinculado. No se ejecuta hasta que el notificador responda éxito.
- **D8**: sin campos nuevos de doctype ⇒ no requiere `bench migrate`; el front requiere `bench build`.
- **D9**: pendiente fuera de alcance: consumo de `qp_SP_Devolution` (NC tipo 5) al revertir; se documenta para la fase del servicio BC.

## Tasks

- [x] T1 Núcleo puro (S2, S3, S4, S6, S7) — inline.
- [x] T2 Puerto notificador + stub real/simulado (S4, S5) — inline.
- [x] T3 Endpoint preview + revertir local (S1, S2, S3, S7) — inline.
- [x] T4 Preparación desvinculación + re-bind (S5, S6) — inline.
- [x] T5 Front botón + modal + flag de contexto (S1, S8) — inline.
- [x] T6 Tests (S1-S7) — inline.

## Log

- **L1**: "el usuario requiere poder hacer esto desde la vista de documenteme Solo Administrador. - este proceso se debe aplicar tanto para facturas q reportaron ya creadas en bc como las q no - aun no hay un servicio disponible en bc, pero re creara un servicios para reversar la creacion de la factura en bc en caso de q si exista. debemos agregar un boton que solo el administrador o administrador documenteme pueden ver y usar que devuelva la factura a su estado de E y notifique a bc (aun no disponible) que la factura volvera a su estado inicial. al revertir el estado debemos anular la informacion que se deribo de esa creacion inicial. no deveriamos eliminarla pero si deberiamos desvincularla. evalua lo q hicimos para devolver la factura a estado E mediante sql para hacerlo ahora desde el front. evalua el impacto de realizar esta actividad tomando en cuenta que debemos hacer el aviso a bc pero a qun no sabemos q enviaremos ni q recibiremos".
- **L2**: "A. Fail-closed pero como lo hariamos, si la factura de reversible porq esta como 'ya registrada en bc' y no requiere ninguna accion de notificacion a bc lo hace localmente. si la factura esta creada por nosotros y necesita notificarse a bc sobre el reverso, le mostraremos un mensaje al usuario de que esa accion a esa factura no esta disponible en este momento, pero internamente debemos dejar todo preparado para cuando tengamos la informacion de bc para revertirla con su servicio, q solo sea inyectar el nuevo servicio".
- **L3**: "solo hay un detalle, en este caso no debemos eliminar toda la traza por lo q se debe guardar en el historial q se revirtio manualmente por x por el motivo x".
- **L4**: "implementa en una rama apartir de develop-documenteme".
- **L5** (implementación): T1-T6 implementadas inline en `feat/documenteme-revert-bc-creation`. Archivos nuevos: `uses_cases/documenteme/revert_creation.py`, `infrastructure/adapters/bc_reversal_adapter.py`, `resources/documenteme/revert_creation.py`, `templates/modal/revert_creation.html`, `tests/test_revert_creation.py`. Modificados: `runtime.py` (puerto `reversal_notifier_fn` real/sim), `_approve_base.py` (re-bind de PI revertida + re-link de PIBC), `pagination.py`, `index.py`, `index.html`, `row.html`, `index.js`.
- **Evidencia**: `test_revert_creation` 17 OK; regresión `test_revert_reject` 22, `test_finalize_external` 26, `test_timeline` 32, `test_approve_base_infra` 32, `test_approve` 136, `test_confirmation_flow_end_to_end` 10, `test_documenteme_clear_assignment` 5, `test_documents_memory` 41, `test_no_receipt_invoice` 14, `test_super_approval` 20, `test_auto_approve` 38, `test_approve_selected_receipts` 7, `test_enrich_document_list` 22, `test_pagination_super_approve` 1 — todos OK. Import real del recurso OK (sin ciclo).
- **Pendiente operativo**: `bench build` (JS). Sin `bench migrate` (no hay campos nuevos). Sin commit (no solicitado); el árbol ya traía WIP no commiteado (batch actions + revertir rechazo), preservado sin tocar.
- **Pendiente fase BC**: completar `bc_reversal_adapter.notify_reversal` con endpoint/payload/normalización; evaluar `qp_SP_Devolution` (NC tipo 5) al ejecutar la desvinculación del caso creado.
