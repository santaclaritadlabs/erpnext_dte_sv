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
					const manual = campo === "dte_condicion_operacion" && frm.__dte_condicion_manual;
					// Una caja siempre emite con su código: el punto de venta del perfil queda fijo.
					const fijo = v.punto_de_venta_fijo && ["dte_establecimiento", "dte_punto_venta"].includes(campo);
					if (!manual && (fijo || sobrescribir.includes(campo) || !frm.doc[campo])) {
						await frm.set_value(campo, v[campo] || "");
					}
				}
				frm.__dte_poniendo = false;
				frm.set_df_property("dte_punto_venta", "read_only", v.punto_de_venta_fijo ? 1 : 0);
				frm.set_df_property("dte_establecimiento", "read_only", v.punto_de_venta_fijo ? 1 : 0);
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
	refresh: (frm) => dte_proponer(frm),
	company: (frm) => dte_proponer(frm, DTE_CAMPOS),
	customer: (frm) => dte_proponer(frm, ["dte_tipo_dte"]),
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
