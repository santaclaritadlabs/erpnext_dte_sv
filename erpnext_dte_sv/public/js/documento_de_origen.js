// Sección «Facturación electrónica (MH)» de la factura de venta, la de punto de venta y la de compra.
// Los valores los propone el servidor (erpnext_dte_sv.eventos); aquí solo se muestran.
const DTE_CAMPOS = ["dte_tipo_dte", "dte_establecimiento", "dte_punto_venta", "dte_condicion_operacion"];
const DTE_SECCION = "Facturación electrónica (MH)";

// Lo que el servidor dice que se ve. No enumerable: Frappe borra del documento lo que el servidor no conoce cada vez que lo
// recalcula, por ejemplo al elegir un artículo, y la sección se escondería.
function dte_marcar(frm, marca, valor) {
	Object.defineProperty(frm.doc, marca, { value: valor, writable: true, configurable: true, enumerable: false });
}

function dte_proponer(frm, sobrescribir = []) {
	if (frm.doc.docstatus !== 0 || !frm.doc.company || !frm.fields_dict.dte_seccion) {
		dte_marcar(frm, "__dte_aplica", !!frm.doc.dte_tipo_dte);
		return dte_mostrar(frm);
	}
	frappe
		.xcall("erpnext_dte_sv.eventos.valores_propuestos", {
			doctype: frm.doctype,
			company: frm.doc.company,
			customer: frm.doc.customer,
			supplier: frm.doc.supplier,
			pos_profile: frm.doc.pos_profile,
			posting_date: frm.doc.posting_date,
			due_date: frm.doc.due_date,
			is_return: frm.doc.is_return,
			is_debit_note: frm.doc.is_debit_note,
			is_consolidated: frm.doc.is_consolidated,
			return_against: frm.doc.return_against,
			is_pos: frm.doc.is_pos,
			// El punto de venta elegido limita los tipos de DTE; al cambiar de empresa se propone otro.
			punto_de_venta: sobrescribir.includes("dte_punto_venta") ? null : frm.doc.dte_punto_venta,
			// En una compra, el tipo de DTE depende también de sus líneas y del documento del proveedor.
			compra: dte_es_compra(frm) ? frm.doc : null,
		})
		.then(async (v) => {
			dte_marcar(frm, "__dte_retiene", v.retiene);
			dte_marcar(frm, "__dte_pide_documento", v.pide_documento);
			frm.refresh_field("dte_documento_proveedor");
			// ERPNext pliega «Supplier Invoice» mientras no tenga número: con retención, ahí se llenan tres datos.
			if (v.pide_documento && v.aplica && !frm.doc.is_return) frm.fields_dict.supplier_invoice_details.collapse(false);
			dte_marcar(frm, "__dte_aplica", v.aplica);
			dte_marcar(frm, "__dte_con_mandantes", v.con_mandantes);
			frm.__dte_habilitados = v.habilitados || [];
			frm.__dte_asociados = v.documentos_asociados || [];
			if (v.aplica) {
				// Al reabrir un borrador: una condición guardada distinta de la propuesta la eligió la persona.
				const guardada = frm.doc.dte_condicion_operacion;
				if (!frm.is_new() && !sobrescribir.length && guardada && guardada !== v.dte_condicion_operacion) {
					frm.__dte_condicion_manual = true;
				}
				frm.__dte_poniendo = true;
				for (const campo of DTE_CAMPOS) {
					// En una nota, el tipo y la condición los fija la factura original.
					const del_original = v.tipo_fijo && ["dte_tipo_dte", "dte_condicion_operacion"].includes(campo);
					// En una venta, la condición la propone el servidor al guardar, por lo cobrado (contado, crédito u otro).
					if (campo === "dte_condicion_operacion" && !del_original) continue;
					// Una caja siempre emite con su código: el punto de venta del perfil queda fijo.
					const fijo = v.punto_de_venta_fijo && ["dte_establecimiento", "dte_punto_venta"].includes(campo);
					// Un tipo que el punto de venta no emite se reemplaza por el propuesto.
					const no_habilitado = campo === "dte_tipo_dte" && !frm.__dte_habilitados.includes(frm.doc[campo]);
					if (fijo || del_original || sobrescribir.includes(campo) || !frm.doc[campo] || no_habilitado) {
						await frm.set_value(campo, v[campo] || "");
					}
				}
				frm.__dte_poniendo = false;
				// Una corrección (amend) conserva el número de control del rechazado, que lleva dentro estos tres datos.
				const correccion = frm.doc.amended_from ? 1 : 0;
				frm.set_df_property("dte_punto_venta", "read_only", v.punto_de_venta_fijo || correccion ? 1 : 0);
				frm.set_df_property("dte_establecimiento", "read_only", v.punto_de_venta_fijo || correccion ? 1 : 0);
				frm.set_df_property("dte_tipo_dte", "read_only", v.tipo_fijo || correccion ? 1 : 0);
				frm.set_df_property("dte_condicion_operacion", "read_only", v.tipo_fijo ? 1 : 0);
			}
			dte_borrador(frm);
			dte_mostrar(frm);
			if (dte_es_compra(frm)) dte_retencion_ya(frm);
		});
}

// El mandante, el aviso y, de una exportación, los datos aduaneros y el tipo de régimen, como los pondrá el servidor al guardar.
function dte_borrador(frm) {
	frm = frm.doc ? frm : cur_frm;
	if (!frm || frm.doc.docstatus !== 0 || !frm.__dte_habilitados || !frm.fields_dict.dte_nota) return;
	// Sin mandantes ni exportación, solo hay que borrar lo que quedó de cuando sí los había, como al marcar la venta de caja.
	if (!frm.doc.__dte_con_mandantes && !frm.__dte_habilitados.includes("11") && !frm.doc.dte_nota && !frm.doc.__dte_aduana) {
		return;
	}
	clearTimeout(frm.__dte_borrador);
	frm.__dte_borrador = setTimeout(async () => {
		const e = await frappe.xcall("erpnext_dte_sv.eventos.borrador", { doc: frm.doc });
		dte_marcar(frm, "__dte_aduana", e.con_aduana);
		frm.doc.dte_mandante = e.mandante;
		frm.doc.dte_nota = e.nota;
		frm.doc.dte_tipo_regimen = e.tipo_de_regimen;
		frm.__dte_asociados = e.documentos_asociados;
		frm.toggle_display("incoterm", !e.exporta || e.con_aduana);
		for (const campo of ["dte_seccion", "dte_mandante", "dte_nota", "dte_tipo_regimen", "dte_seccion_aduana", "dte_seccion_transporte"]) {
			frm.refresh_field(campo);
		}
	}, 600);
}

function dte_es_compra(frm) {
	return frm.doctype === "Purchase Invoice";
}

// Frappe no vuelve a dibujar el título de una sección cuando cambia su «label».
function dte_titulo(frm, campo, texto) {
	const seccion = frm.fields_dict[campo];
	seccion.df.label = texto;
	seccion.head.contents()[0].textContent = texto;
}

async function dte_mostrar(frm) {
	frm.refresh_field("dte_seccion");
	const seccion = frm.fields_dict.dte_seccion;
	if (!seccion || !frm.doc.__dte_aplica) return;
	const completos = DTE_CAMPOS.every((c) => frm.doc[c]);
	if (!completos) {
		// Frappe la mantiene abierta mientras falte un valor (collapsible_depends_on).
		return dte_titulo(frm, "dte_seccion", DTE_SECCION);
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
	const linea = [sin_codigo(tipo), est.replace(" · ", " "), pdv.replace(" · ", " ")];
	// Un comprobante de retención no lleva la condición de la operación.
	if (frm.fields_dict.dte_condicion_operacion.disp_status !== "None") linea.push(sin_codigo(cond));
	dte_titulo(frm, "dte_seccion", `${DTE_SECCION}: ${linea.join(" · ")}`);
}

const dte_eventos = {
	setup(frm) {
		// custom_refresh corre después del refresh de ERPNext, que es quien agrega los botones que dte_notas quita.
		frm.cscript.custom_refresh = () => dte_notas(frm);
		frm.set_query("dte_tipo_dte", () => ({ filters: { name: ["in", frm.__dte_habilitados || []] } }));
		frm.set_query("dte_establecimiento", () => ({ filters: { emisor: frm.doc.company, activo: 1 } }));
		frm.set_query("dte_punto_venta", () => ({
			filters: { establecimiento: frm.doc.dte_establecimiento, activo: 1 },
		}));
		if (!frm.fields_dict.dte_documentos_asociados) return; // una factura de compra no los lleva
		frm.set_query("de_quien", "dte_documentos_asociados", () => ({
			filters: { name: ["in", frm.__dte_asociados || []] },
		}));
	},
	refresh(frm) {
		dte_proponer(frm);
		dte_botones(frm);
		erpnext_dte_sv.seccion_caja(frm);
	},
	company: (frm) => dte_proponer(frm, DTE_CAMPOS),
	return_against: (frm) => dte_proponer(frm),
	is_debit_note: (frm) => dte_proponer(frm),
	customer(frm) {
		dte_proponer(frm, ["dte_tipo_dte"]);
		dte_retencion(frm);
	},
	supplier: (frm) => dte_proponer(frm, ["dte_tipo_dte"]),
	dte_documento_proveedor: (frm) => dte_proponer(frm),
	before_save: (frm) => dte_retencion_ya(frm),
	async before_submit(frm) {
		if (!dte_es_compra(frm)) return;
		const aviso = await frappe.xcall("erpnext_dte_sv.retencion.aviso_al_validar", { doc: frm.doc });
		if (!aviso) return;
		await new Promise((seguir) =>
			frappe.confirm(`${frappe.utils.escape_html(aviso)}<br><br>${__("¿Validar la compra?")}`, seguir, () => {
				frappe.validated = false;
				seguir();
			})
		);
	},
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
	dte_tipo_dte(frm) {
		frm.refresh_field("dte_seccion_asociados");
		dte_borrador(frm);
		dte_retencion(frm); // la percepción es solo del crédito fiscal
		return dte_mostrar(frm);
	},
	dte_regimen: (frm) => dte_borrador(frm),
	dte_punto_venta: (frm) => (frm.__dte_poniendo ? dte_mostrar(frm) : dte_proponer(frm)),
};

frappe.ui.form.on("Sales Invoice", dte_eventos);
frappe.ui.form.on("POS Invoice", dte_eventos);
frappe.ui.form.on("Purchase Invoice", dte_eventos);
for (const hija of ["Sales Invoice Item", "POS Invoice Item"]) {
	const cambio = (frm) => {
		dte_borrador(frm);
		dte_retencion(frm);
	};
	frappe.ui.form.on(hija, { qty: dte_retencion, rate: dte_retencion, item_code: cambio, items_remove: cambio });
}
frappe.ui.form.on("Purchase Invoice Item", {
	qty: dte_retencion,
	rate: dte_retencion,
	item_code: dte_retencion,
	items_remove: dte_retencion,
});

// --- Retención y percepción de IVA del 1 %: las mismas reglas del servidor, para ver el total antes de cobrar ---
function dte_retencion(frm) {
	frm = frm.doc ? frm : cur_frm;
	if (!frm || frm.doc.docstatus !== 0 || !dte_con_filas(frm)) return;
	clearTimeout(frm.__dte_retencion);
	// En una compra, las líneas dicen además si da un DTE.
	frm.__dte_retencion = setTimeout(() => (dte_es_compra(frm) ? dte_proponer(frm) : dte_retencion_ya(frm)), 600);
}

// Si el documento puede llevar filas del conector.
function dte_con_filas(frm) {
	return dte_es_compra(frm) ? frm.doc.__dte_retiene && frm.doc.supplier : frm.doc.__dte_aplica && frm.doc.customer;
}

function dte_retencion_ya(frm) {
	if (frm.doc.docstatus !== 0 || !dte_con_filas(frm)) return;
	return frappe
		.xcall("erpnext_dte_sv.retencion.filas_propuestas", { doc: frm.doc })
		.then((r) => {
			if (!r) return;
			if (dte_es_compra(frm)) frm.set_df_property("grand_total", "description", r.total_al_proveedor);
			const del_conector = (t) => t.charge_type === "Actual" && r.rotulos.includes(t.description);
			const actuales = (frm.doc.taxes || []).filter(del_conector);
			const clave = (filas) => filas.map((t) => `${t.description} ${flt(t.tax_amount, 2)}`).join();
			if (clave(actuales) === clave(r.filas)) return;
			actuales.forEach((t) => frm.get_field("taxes").grid.grid_rows_by_docname[t.name]?.remove());
			frm.doc.taxes = (frm.doc.taxes || []).filter((t) => !actuales.includes(t));
			r.filas.forEach((fila) => frm.add_child("taxes", { charge_type: "Actual", ...fila }));
			frm.refresh_field("taxes");
			frm.trigger("calculate_taxes_and_totals");
		});
}

// --- Botones del DTE: los dibuja dte_acciones.js con las acciones que el servidor dice que aplican ---
const DTE_GRUPO = "DTE";
// El registro DTE tiene además las acciones sobre la representación gráfica y los eventos.
const DTE_EN_LA_FACTURA = ["imprimir", "reenviar", "emitir_ahora", "consultar"];

async function dte_botones(frm) {
	if (frm.doc.docstatus === 0 || !frm.doc.dte) return;
	const todos = await frappe.xcall("erpnext_dte_sv.entrega.del_documento", { doctype: frm.doc.doctype, name: frm.doc.name });
	const varios = todos.length > 1;
	dte_marcar(frm, "__dte_varios", varios);
	if (varios) frm.get_field("dte_lista").html(dte_tabla(todos));
	frm.refresh_field("dte_lista");
	if (todos.some((d) => ["Transmitiendo", "Procesado", "Contingencia"].includes(d.estado))) {
		// Se cancela solo un DTE que el MH no tiene: con sello se invalida («Invalidar DTE»); en camino, se espera.
		frm.page.clear_secondary_action();
	}
	todos.forEach((d) => dte_botones_de(frm, d, varios));
}

function dte_botones_de(frm, d, varios) {
	const grupo = varios ? d.sigla : DTE_GRUPO;
	const roles = frappe.user_roles;
	const admin = roles.includes("System Manager") || roles.includes("Administrador DTE");
	if (admin) frm.add_custom_button(__("Ver DTE"), () => frappe.set_route("Form", "DTE", d.name), grupo);
	if (d.estado === "Contingencia") {
		frm.dashboard.set_headline(__("DTE emitido en contingencia, sin sello todavía: {0}", [frappe.utils.escape_html(
			d.etapa_contingencia || "")]));
	}
	erpnext_dte_sv.botones_del_dte(frm, { nombre: d.name, correo: d.correo_receptor, grupo,
		acciones: (d.acciones || []).filter((a) => DTE_EN_LA_FACTURA.includes(a)) });
	erpnext_dte_sv.seccion_invalidacion(frm, { doctype: frm.doc.doctype, name: frm.doc.name, dte: d.name, grupo,
		titulo: varios ? d.tipo : "" });
}

// Los DTE de un documento que da más de uno, el principal primero.
function dte_tabla(todos) {
	const esc = (t) => frappe.utils.escape_html(t || "");
	const filas = todos.map((d) => `<tr><td>${esc(d.tipo)}</td><td>${esc(d.numero_control || d.name)}</td>
		<td>${esc(d.estado)}</td><td>${esc(d.situacion)}</td></tr>`);
	return dte_tabla_html([__("Tipo"), __("Número de control"), __("Estado"), __("Situación")], filas);
}

function dte_tabla_html(columnas, filas) {
	return `<div class="table-responsive"><table class="table table-bordered"><thead><tr>${columnas
		.map((c) => `<th scope="col">${c}</th>`).join("")}</tr></thead><tbody>${filas.join("")}</tbody></table></div>`;
}

// --- Notas sobre un crédito fiscal o retornos sobre una factura: la tabla, «Valor ajustado (MH)» y los botones que reemplazan al de devolución de ERPNext ---
async function dte_notas(frm) {
	dte_marcar(frm, "__dte_notas", false);
	dte_marcar(frm, "__dte_valor_ajustado", false);
	if (frm.doc.docstatus === 1 && frm.doc.dte) {
		const n = await frappe.xcall("erpnext_dte_sv.notas.de_la_factura", { doctype: frm.doctype, name: frm.doc.name });
		if (n) {
			if (!n.con_la_de_erpnext) for (const boton of [__("Return / Credit Note"), __("Return / Debit Note"), __("Return")]) frm.remove_custom_button(boton, __("Create"));
			for (const [tipo, boton] of [["05", __("Nota de crédito")], ["18", __("Retorno")]]) {
				if (n.se_ofrecen.includes(tipo)) {
					const devolver = frm.doctype === "Purchase Invoice" ? "make_debit_note" : "make_sales_return";
					frm.add_custom_button(boton, () => frm.cscript[devolver](), __("Create"));
				}
			}
			if (n.se_ofrecen.includes("06")) {
				frm.add_custom_button(__("Nota de débito"), () =>
					frappe.model.open_mapped_doc({ method: "erpnext_dte_sv.notas.nota_de_debito", frm }), __("Create"));
			}
			dte_marcar(frm, "__dte_notas", n.con_seccion);
			dte_marcar(frm, "__dte_valor_ajustado", n.con_valor_ajustado);
			frm.get_field("dte_notas").html(dte_tabla_de_notas(n, erpnext.get_currency(frm.doc.company))); // el DTE va en dólares, la factura puede ir en otra moneda
			dte_titulo(frm, "dte_seccion_notas", __(n.seccion.titulo));
		}
	}
	for (const campo of ["dte_seccion_notas", "dte_notas", "dte_valor_ajustado"]) frm.refresh_field(campo);
}

function dte_tabla_de_notas({ filas, seccion }, moneda) {
	if (!filas.length) return `<p class="text-muted">${__(seccion.vacia)}</p>`;
	const esc = (t) => frappe.utils.escape_html(t || "");
	const columnas = [__("Tipo"), __("Fecha"), __(seccion.referencia), __("Monto total"), __("Estado del DTE"), __(seccion.documento)];
	const cuerpo = filas.map((f) => `<tr><td>${esc(f.tipo)}</td><td>${frappe.datetime.str_to_user(f.fecha)}</td>
		<td>${esc(f.referencia)}</td><td class="text-right">${format_currency(f.monto, moneda)}</td><td>${esc(f.estado)}</td>
		<td><a href="${frappe.utils.get_form_link(f.doctype, f.documento)}">${esc(f.documento)}</a></td></tr>`);
	return dte_tabla_html(columnas, cuerpo);
}
