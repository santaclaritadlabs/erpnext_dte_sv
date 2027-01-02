// Sección «Facturación electrónica (MH)» de la factura de venta, la de punto de venta, la de compra, la entrega y la transferencia de material.
// Los valores los propone el servidor (erpnext_dte_sv.eventos); aquí solo se muestran.
const DTE_CAMPOS = ["dte_tipo_dte", "dte_establecimiento", "dte_punto_venta", "dte_condicion_operacion", "dte_titulo_bienes"];
// Una entrega lleva el título de los bienes en vez de la condición de la operación.
const dte_campos = (frm) => DTE_CAMPOS.filter((c) => frm.fields_dict[c]);
const DTE_SECCION = "Facturación electrónica (MH)";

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
			is_opening: frm.doc.is_opening,
			// El punto de venta elegido limita los tipos de DTE; al cambiar de empresa se propone otro.
			punto_de_venta: sobrescribir.includes("dte_punto_venta") ? null : frm.doc.dte_punto_venta,
			// En una compra, el tipo de DTE depende también de sus líneas y del documento del proveedor; una entrega, una transferencia o una venta liquidada puede no dar uno.
			documento: dte_es_compra(frm) || dte_es_entrega(frm) ? frm.doc : { dte_operacion: frm.doc.dte_operacion, dte_reemplaza_a: frm.doc.dte_reemplaza_a, dte_recuperado: frm.doc.dte_recuperado },
		})
		.then(async (v) => {
			dte_marcar(frm, "__dte_retiene", v.retiene);
			dte_marcar(frm, "__dte_pide_documento", v.pide_documento);
			frm.refresh_field("dte_documento_proveedor");
			if (v.renta) dte_renta(frm, v.renta);
			// En una venta, la retención de ERPNext suma al total y el DTE saldría mal (DTE-RENTA-13).
			if (frm.doctype === "Sales Invoice") ["apply_tds", "section_tax_withholding_entry"].forEach((c) => frm.toggle_display(c, !v.aplica));
			if (dte_es_compra(frm)) {
				// ERPNext pliega «Supplier Invoice» mientras no tenga número.
				if (v.pide_numero) frm.fields_dict.supplier_invoice_details.collapse(false);
				// Con el asterisco, pero sin «reqd», que impediría guardar el borrador. Frappe llama a set_required cada vez que lo dibuja.
				const numero = frm.fields_dict.bill_no;
				numero.set_required = () => $(numero.label_area).toggleClass("reqd", Boolean(v.pide_numero));
				numero.set_required();
			}
			if (frm.fields_dict.dte_operacion && dte_consignacion(frm, v.en_consignacion)) return;
			dte_marcar(frm, "__dte_aplica", v.aplica);
			if (v.saldo_inicial) dte_situacion(frm, v.saldo_inicial);
			dte_marcar(frm, "__dte_con_mandantes", v.con_mandantes);
			dte_marcar(frm, "__dte_propina", v.con_propina);
			frm.__dte_con_propina = v.con_propina; // al guardar, la marca del documento se pierde y la caja ya abrió el pago
			frm.refresh_field("dte_propina");
			frm.__dte_habilitados = v.habilitados || [];
			frm.__dte_asociados = v.documentos_asociados || [];
			if (dte_es_transferencia(frm)) {
				// El título y el cliente los dicen los almacenes, no la persona.
				frm.doc.dte_titulo_bienes = v.dte_titulo_bienes;
				frm.doc.dte_cliente = v.dte_cliente;
				frm.refresh_fields(["dte_titulo_bienes", "dte_cliente"]);
			}
			if (v.aplica) {
				// Al reabrir un borrador: una condición guardada distinta de la propuesta la eligió la persona.
				const guardada = frm.doc.dte_condicion_operacion;
				if (!frm.is_new() && !sobrescribir.length && guardada && guardada !== v.dte_condicion_operacion) {
					frm.__dte_condicion_manual = true;
				}
				frm.__dte_poniendo = true;
				for (const campo of dte_campos(frm)) {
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

// «La empresa asume la renta» se toma del proveedor al elegirlo; después manda la persona. La renta se calcula al guardar.
function dte_renta(frm, { calcula, asume, constancia_entregada }) {
	dte_marcar(frm, "__dte_calcula_renta", calcula);
	dte_marcar(frm, "__dte_constancia_entregada", constancia_entregada);
	if (calcula && frm.doc.supplier && frm.doc.dte_asume_de !== frm.doc.supplier && !frm.doc.is_return) {
		frm.doc.dte_asume_de = frm.doc.supplier;
		frm.doc.dte_asume_renta = asume;
	}
	["dte_asume_renta", "dte_constancia_entregada"].forEach((c) => frm.refresh_field(c));
}

// La venta liquidada solo se ofrece si el cliente tiene un almacén en consignación. Devuelve true si cambió la operación, que
// vuelve a proponer los demás valores.
function dte_consignacion(frm, almacenes) {
	frm.__dte_en_consignacion = almacenes;
	dte_marcar(frm, "__dte_en_consignacion", !!almacenes.length);
	frm.refresh_field("dte_operacion");
	if (almacenes.length || !dte_liquidada(frm)) return false;
	frm.set_value("dte_operacion", "Venta");
	return true;
}

function dte_liquidada(frm) {
	return !!frm.doc.dte_operacion && frm.doc.dte_operacion !== "Venta";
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

function dte_es_entrega(frm) {
	return frm.doctype === "Delivery Note" || dte_es_transferencia(frm);
}

function dte_es_transferencia(frm) {
	return frm.doctype === "Stock Entry";
}

// Frappe no vuelve a dibujar el título de una sección cuando cambia su «label».
function dte_titulo(frm, campo, texto) {
	const seccion = frm.fields_dict[campo];
	seccion.df.label = texto;
	seccion.head.contents()[0].textContent = texto;
}

// El servidor la guarda; aquí se adelanta en el borrador.
function dte_situacion(frm, texto) {
	frm.doc.dte_situacion = texto;
	for (const campo of ["dte_situacion", ...DTE_CAMPOS]) frm.refresh_field(campo);
}

async function dte_mostrar(frm) {
	frm.refresh_field("dte_seccion");
	const seccion = frm.fields_dict.dte_seccion;
	if (!seccion) return;
	if (dte_liquidada(frm) && !frm.doc.dte_situacion) return dte_titulo(frm, "dte_seccion", DTE_SECCION);
	if (!frm.doc.dte && (frm.doc.dte_situacion || "").startsWith("Sin DTE")) {
		return dte_titulo(frm, "dte_seccion", `${DTE_SECCION}: ${frm.doc.dte_situacion}`);
	}
	if (!frm.doc.__dte_aplica) return;
	const completos = dte_campos(frm).every((c) => frm.doc[c]);
	if (!completos) {
		// Frappe la mantiene abierta mientras falte un valor (collapsible_depends_on).
		return dte_titulo(frm, "dte_seccion", DTE_SECCION);
	}
	// Plegada, en una línea: «Factura · M001 Casa matriz · P001 Caja 1 · Contado»
	const titulos = await Promise.all(
		dte_campos(frm).map((c) => {
			const dt = frm.fields_dict[c].df.options;
			return frappe.utils.get_link_title(dt, frm.doc[c]) || frappe.utils.fetch_link_title(dt, frm.doc[c]);
		})
	);
	const [tipo, est, pdv, ultimo] = titulos.map((t, i) => t || frm.doc[dte_campos(frm)[i]]);
	const sin_codigo = (t) => t.split(" · ").pop();
	const linea = [sin_codigo(tipo), est.replace(" · ", " "), pdv.replace(" · ", " ")];
	// Un comprobante de retención no lleva la condición de la operación.
	if (frm.fields_dict.dte_condicion_operacion?.disp_status !== "None") linea.push(sin_codigo(ultimo));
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
		if (!frm.fields_dict.dte_documentos_asociados) return; // una factura de compra y una entrega no los llevan
		frm.set_query("dte_liquidacion", () => ({
			filters: { company: frm.doc.company, customer: frm.doc.customer, docstatus: 1, dte_estado: "Procesado" },
		}));
		frm.set_query("de_quien", "dte_documentos_asociados", () => ({
			filters: { name: ["in", frm.__dte_asociados || []] },
		}));
	},
	refresh(frm) {
		dte_proponer(frm);
		erpnext_dte_sv.botones_del_documento(frm);
		erpnext_dte_sv.seccion_caja(frm);
	},
	company: (frm) => dte_proponer(frm, DTE_CAMPOS),
	return_against: (frm) => dte_proponer(frm),
	is_debit_note: (frm) => dte_proponer(frm),
	is_opening(frm) {
		if (!frm.doc.dte) dte_situacion(frm, "");
		dte_proponer(frm);
	},
	customer(frm) {
		dte_proponer(frm, ["dte_tipo_dte"]);
		dte_retencion(frm);
	},
	supplier: (frm) => dte_proponer(frm, ["dte_tipo_dte"]),
	dte_documento_proveedor: (frm) => dte_proponer(frm),
	before_save: (frm) => dte_retencion_ya(frm),
	async before_submit(frm) {
		const con_entregas = !dte_es_entrega(frm) && (frm.doc.items || []).some((it) => it.delivery_note || it.dte_entrega_original);
		if (!dte_es_compra(frm) && !con_entregas) return;
		const modulo = dte_es_compra(frm) ? "retencion" : "relacionados";
		const aviso = await frappe.xcall(`erpnext_dte_sv.${modulo}.aviso_al_validar`, { doc: frm.doc });
		if (!aviso) return;
		await new Promise((seguir) =>
			frappe.confirm(`${frappe.utils.escape_html(aviso)}<br><br>${dte_es_compra(frm) ? __("¿Validar la compra?") : __("¿Desea continuar?")}`, seguir, () => {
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
		frm.refresh_field("dte_liquidacion");
		frm.refresh_field("dte_propina");
		dte_borrador(frm);
		dte_retencion(frm); // la percepción es solo del crédito fiscal
		return dte_mostrar(frm);
	},
	dte_titulo_bienes: (frm) => dte_mostrar(frm),
	async dte_operacion(frm) {
		if (dte_liquidada(frm)) {
			frm.fields_dict.dte_seccion.collapse(false); // pide el código
			await frm.set_value("update_stock", 1);
			// ERPNext lo pone en todas las líneas, también en las que se agreguen después.
			if (!(frm.__dte_en_consignacion || []).includes(frm.doc.set_warehouse)) {
				await frm.set_value("set_warehouse", (frm.__dte_en_consignacion || [])[0]);
			}
		}
		dte_proponer(frm);
	},
	dte_regimen: (frm) => dte_borrador(frm),
	dte_punto_venta(frm) {
		dte_retencion(frm); // cada punto de venta dice si cobra propina
		return frm.__dte_poniendo ? dte_mostrar(frm) : dte_proponer(frm);
	},
	dte_propina(frm) {
		frm.doc.dte_propina_escrita = 1; // desde aquí ya no se sugiere
		return dte_retencion_ya(frm); // la caja espera el total nuevo
	},
};

frappe.ui.form.on("Sales Invoice", dte_eventos);
frappe.ui.form.on("POS Invoice", dte_eventos);
frappe.ui.form.on("Purchase Invoice", dte_eventos);
frappe.ui.form.on("Delivery Note", dte_eventos);
const dte_transferir = (frm) => {
	clearTimeout(frm.__dte_transferencia);
	frm.__dte_transferencia = setTimeout(() => dte_proponer(frm), 600);
};
frappe.ui.form.on("Stock Entry", { ...dte_eventos, purpose: dte_transferir, from_warehouse: dte_transferir, to_warehouse: dte_transferir });
frappe.ui.form.on("Stock Entry Detail", { s_warehouse: dte_transferir, t_warehouse: dte_transferir, items_remove: dte_transferir });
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

// --- Retención y percepción de IVA del 1 % y propina: las mismas reglas del servidor, para ver el total antes de cobrar ---
function dte_retencion(frm) {
	frm = frm.doc ? frm : cur_frm;
	if (!frm || frm.doc.docstatus !== 0 || !dte_con_filas(frm)) return;
	clearTimeout(frm.__dte_retencion);
	// En una compra, las líneas dicen además si da un DTE.
	frm.__dte_retencion = setTimeout(() => (dte_es_compra(frm) ? dte_proponer(frm) : dte_retencion_ya(frm)), 600);
}

// Si el documento puede llevar filas del conector.
function dte_con_filas(frm) {
	if (dte_es_entrega(frm)) return false;
	return dte_es_compra(frm) ? frm.doc.__dte_retiene && frm.doc.supplier : frm.doc.__dte_aplica && frm.doc.customer;
}

function dte_retencion_ya(frm) {
	if (frm.doc.docstatus !== 0 || !dte_con_filas(frm)) return;
	return frappe
		.xcall("erpnext_dte_sv.retencion.filas_propuestas", { doc: frm.doc })
		.then((r) => {
			if (!r) return;
			if (dte_es_compra(frm)) frm.set_df_property("grand_total", "description", r.total_al_proveedor);
			if (frm.fields_dict.dte_propina) {
				frm.doc.dte_propina = r.propina;
				frm.refresh_field("dte_propina");
			}
			const del_conector = (t) => t.charge_type === "Actual" && r.rotulos.includes(t.description);
			const actuales = (frm.doc.taxes || []).filter(del_conector);
			const clave = (filas) => filas.map((t) => `${t.description} ${flt(t.tax_amount, 2)}`).join();
			// En una devolución con propina, ERPNext calcularía el descuento de la venta también sobre ella.
			const rebaja = flt(r.porcentaje_de_descuento);
			const cambia = frm.doc.is_return && Math.abs(rebaja - flt(frm.doc.additional_discount_percentage)) > 1e-6;
			if (cambia) {
				frm.doc.additional_discount_percentage = rebaja;
				frm.refresh_field("additional_discount_percentage");
			}
			if (!cambia && clave(actuales) === clave(r.filas)) return;
			actuales.forEach((t) => frm.get_field("taxes").grid.grid_rows_by_docname[t.name]?.remove());
			frm.doc.taxes = (frm.doc.taxes || []).filter((t) => !actuales.includes(t));
			r.filas.forEach((fila) => frm.add_child("taxes", { charge_type: "Actual", ...fila }));
			frm.refresh_field("taxes");
			frm.trigger("calculate_taxes_and_totals");
		});
}

// --- Notas sobre un crédito fiscal o retornos sobre una factura: la tabla, «Valor ajustado (MH)» y los botones que reemplazan al de devolución de ERPNext ---
async function dte_notas(frm) {
	if (!frm.fields_dict.dte_notas) return;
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
