// Sección «Facturación electrónica (MH)» de la factura de venta y la de punto de venta.
// Los valores los propone el servidor (erpnext_dte_sv.eventos); aquí solo se muestran.
const DTE_CAMPOS = ["dte_tipo_dte", "dte_establecimiento", "dte_punto_venta", "dte_condicion_operacion"];
const DTE_SECCION = "Facturación electrónica (MH)";

function dte_proponer(frm, sobrescribir = []) {
	if (frm.doc.docstatus !== 0 || !frm.doc.company || !frm.fields_dict.dte_seccion) {
		frm.doc.__dte_aplica = !!frm.doc.dte_tipo_dte;
		return dte_mostrar(frm);
	}
	frappe
		.xcall("erpnext_dte_sv.eventos.valores_propuestos", {
			doctype: frm.doctype,
			company: frm.doc.company,
			customer: frm.doc.customer,
			pos_profile: frm.doc.pos_profile,
			posting_date: frm.doc.posting_date,
			due_date: frm.doc.due_date,
			is_return: frm.doc.is_return,
			is_consolidated: frm.doc.is_consolidated,
		})
		.then(async (v) => {
			frm.doc.__dte_aplica = v.aplica;
			frm.__dte_habilitados = v.habilitados || [];
			if (v.aplica) {
				// Al reabrir un borrador: una condición guardada distinta de la propuesta la eligió la persona.
				const guardada = frm.doc.dte_condicion_operacion;
				if (!frm.is_new() && !sobrescribir.length && guardada && guardada !== v.dte_condicion_operacion) {
					frm.__dte_condicion_manual = true;
				}
				frm.__dte_poniendo = true;
				for (const campo of DTE_CAMPOS) {
					// La condición la propone el servidor al guardar, por lo cobrado (contado, crédito u otro).
					if (campo === "dte_condicion_operacion") continue;
					// Una caja siempre emite con su código: el punto de venta del perfil queda fijo.
					const fijo = v.punto_de_venta_fijo && ["dte_establecimiento", "dte_punto_venta"].includes(campo);
					if ((fijo || sobrescribir.includes(campo) || !frm.doc[campo])) {
						await frm.set_value(campo, v[campo] || "");
					}
				}
				frm.__dte_poniendo = false;
				// Una corrección (amend) conserva el número de control del rechazado, que lleva dentro estos tres datos.
				const correccion = frm.doc.amended_from ? 1 : 0;
				frm.set_df_property("dte_punto_venta", "read_only", v.punto_de_venta_fijo || correccion ? 1 : 0);
				frm.set_df_property("dte_establecimiento", "read_only", v.punto_de_venta_fijo || correccion ? 1 : 0);
				frm.set_df_property("dte_tipo_dte", "read_only", correccion);
			}
			dte_mostrar(frm);
		});
}

async function dte_mostrar(frm) {
	frm.refresh_field("dte_seccion");
	const seccion = frm.fields_dict.dte_seccion;
	if (!seccion || !frm.doc.__dte_aplica) return;
	const completos = DTE_CAMPOS.every((c) => frm.doc[c]);
	if (!completos) {
		// Frappe la mantiene abierta mientras falte un valor (collapsible_depends_on).
		return frm.set_df_property("dte_seccion", "label", DTE_SECCION);
	}
	// Plegada, en una línea: «Factura · M001 Casa matriz · P001 Caja 1 · Contado»
	const titulos = await Promise.all(
		DTE_CAMPOS.map((c) => {
			const dt = frm.fields_dict[c].df.options;
			return frappe.utils.get_link_title(dt, frm.doc[c]) || frappe.utils.fetch_link_title(dt, frm.doc[c]);
		})
	);
	const [tipo, est, pdv, cond] = titulos.map((t, i) => t || frm.doc[DTE_CAMPOS[i]]);
	const sin_codigo = (t) => t.split(" · ").pop();
	const linea = [sin_codigo(tipo), est.replace(" · ", " "), pdv.replace(" · ", " "), sin_codigo(cond)].join(" · ");
	frm.set_df_property("dte_seccion", "label", `${DTE_SECCION}: ${linea}`);
}

const dte_eventos = {
	setup(frm) {
		frm.set_query("dte_tipo_dte", () => ({ filters: { name: ["in", frm.__dte_habilitados || []] } }));
		frm.set_query("dte_establecimiento", () => ({ filters: { emisor: frm.doc.company, activo: 1 } }));
		frm.set_query("dte_punto_venta", () => ({
			filters: { establecimiento: frm.doc.dte_establecimiento, activo: 1 },
		}));
	},
	refresh(frm) {
		dte_proponer(frm);
		dte_botones(frm);
	},
	company: (frm) => dte_proponer(frm, DTE_CAMPOS),
	customer(frm) {
		dte_proponer(frm, ["dte_tipo_dte"]);
		dte_retencion(frm);
	},
	before_save: (frm) => dte_retencion_ya(frm),
	pos_profile: (frm) => dte_proponer(frm, ["dte_establecimiento", "dte_punto_venta"]),
	// Al marcar «Incluir pago (POS)», ERPNext pone el perfil en el servidor sin disparar su evento
	// y al terminar dispara update_stock.
	update_stock: (frm) => dte_proponer(frm),
	posting_date: (frm) => dte_proponer(frm, ["dte_condicion_operacion"]),
	due_date: (frm) => dte_proponer(frm, ["dte_condicion_operacion"]),
	dte_condicion_operacion(frm) {
		if (!frm.__dte_poniendo) frm.__dte_condicion_manual = true;
		dte_mostrar(frm);
	},
	dte_establecimiento(frm) {
		if (!frm.__dte_poniendo && frm.doc.dte_punto_venta) frm.set_value("dte_punto_venta", "");
		dte_mostrar(frm);
	},
	dte_tipo_dte: (frm) => dte_mostrar(frm),
	dte_punto_venta: (frm) => dte_mostrar(frm),
};

frappe.ui.form.on("Sales Invoice", dte_eventos);
frappe.ui.form.on("POS Invoice", dte_eventos);
for (const hija of ["Sales Invoice Item", "POS Invoice Item"]) {
	frappe.ui.form.on(hija, { qty: dte_retencion, rate: dte_retencion, item_code: dte_retencion, items_remove: dte_retencion });
}

// --- Retención de IVA del 1 %: la misma regla del servidor, para ver el total antes de cobrar ---
const DTE_ROTULO_RETENCION = "Retención IVA 1 % (art. 162 CT)";

function dte_retencion(frm) {
	frm = frm.doc ? frm : cur_frm;
	if (!frm || frm.doc.docstatus !== 0 || !frm.doc.__dte_aplica) return;
	clearTimeout(frm.__dte_retencion);
	frm.__dte_retencion = setTimeout(() => dte_retencion_ya(frm), 600);
}

function dte_retencion_ya(frm) {
	if (frm.doc.docstatus !== 0 || !frm.doc.__dte_aplica || !frm.doc.customer) return;
	return frappe
		.xcall("erpnext_dte_sv.emision.retencion_propuesta", { doc: frm.doc })
		.then((r) => {
			if (!r) return;
			const filas = (frm.doc.taxes || []).filter((t) => t.description === r.rotulo && t.charge_type === "Actual");
			const igual = filas.length === 1 && flt(filas[0].tax_amount, 2) === -flt(r.monto, 2);
			if (igual || (!filas.length && !r.monto)) return;
			filas.forEach((t) => frm.get_field("taxes").grid.grid_rows_by_docname[t.name]?.remove());
			frm.doc.taxes = (frm.doc.taxes || []).filter((t) => !filas.includes(t));
			if (r.monto) {
				frm.add_child("taxes", {
					charge_type: "Actual", account_head: r.cuenta, description: r.rotulo, tax_amount: -r.monto,
				});
			}
			frm.refresh_field("taxes");
			frm.trigger("calculate_taxes_and_totals");
		});
}

// --- Botones del DTE (RNF-098: cada botón una sola acción, solo cuando aplica) ---
const DTE_GRUPO = "DTE";

async function dte_botones(frm) {
	if (frm.doc.docstatus === 0 || !frm.doc.dte) return;
	const d = (await frappe.xcall("erpnext_dte_sv.entrega.del_documento", { doctype: frm.doc.doctype, name: frm.doc.name })) || {};
	const roles = frappe.user_roles;
	const admin = roles.includes("System Manager") || roles.includes("Administrador DTE");
	if (admin) frm.add_custom_button(__("Ver DTE"), () => frappe.set_route("Form", "DTE", frm.doc.dte), DTE_GRUPO);
	if (["Transmitiendo", "Procesado", "Contingencia"].includes(d.estado)) {
		// Se cancela solo un DTE que el MH no tiene: con sello se invalida (otra parte); en camino, se espera.
		frm.page.clear_secondary_action();
	}
	if (d.estado === "Contingencia") {
		frm.dashboard.set_headline(__("DTE emitido en contingencia, sin sello todavía: {0}", [frappe.utils.escape_html(
			d.etapa_contingencia || "")]));
	}
	if (["Procesado", "Contingencia"].includes(d.estado)) {
		frm.add_custom_button(__("Imprimir DTE"), () => dte_imprimir(frm.doc.dte), DTE_GRUPO);
		frm.add_custom_button(__("Reenviar DTE por correo"), () => dte_reenviar(frm.doc.dte, d.correo_receptor), DTE_GRUPO);
	}
	if (admin && d.estado === "Pendiente") {
		frm.add_custom_button(__("Emitir DTE ahora"), () =>
			frappe.xcall("erpnext_dte_sv.emision.emitir_ahora", { nombre: frm.doc.dte }).then(() =>
				frappe.show_alert({ message: __("DTE en cola para emitir"), indicator: "blue" })), DTE_GRUPO);
	}
	if (admin && ["Transmitiendo", "Contingencia"].includes(d.estado)) {
		frm.add_custom_button(__("Consultar DTE en el MH"), () =>
			frappe.xcall("erpnext_dte_sv.emision.consultar_en_el_mh", { nombre: frm.doc.dte }).then(() => frm.reload_doc()),
			DTE_GRUPO);
	}
}

function dte_imprimir(nombre) {
	const url = `/api/method/erpnext_dte_sv.entrega.imprimir?nombre=${encodeURIComponent(nombre)}`;
	const w = window.open(url);
	if (!w) frappe.msgprint(__("Permite las ventanas emergentes para imprimir el DTE."));
}

function dte_reenviar(nombre, correo) {
	frappe.prompt(
		{ fieldname: "correo", fieldtype: "Data", options: "Email", label: __("Correo"), default: correo || "", reqd: 1 },
		(v) => frappe.xcall("erpnext_dte_sv.entrega.reenviar", { nombre, correo: v.correo }).then((a) =>
			frappe.show_alert({ message: __("DTE en cola para {0}", [a]), indicator: "green" })),
		__("Reenviar DTE por correo"), __("Enviar"));
}
