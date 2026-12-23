// Lo que comparten los formularios del cliente y del proveedor. El servidor propone (erpnext_dte_sv.personas).
frappe.provide("erpnext_dte_sv");

// Muestra la sección del MH solo si alguna empresa del sitio emite un tipo de DTE que use esos datos.
erpnext_dte_sv.tipos_de_la_persona = async function (frm) {
	const tipos = await frappe.xcall("erpnext_dte_sv.personas.tipos_configurados", { doctype: frm.doctype });
	frm.toggle_display("dte_seccion", tipos.length > 0);
	return tipos;
};

// Los valores que propone el servidor y la advertencia del tipo de documento, que no impide guardar.
erpnext_dte_sv.proponer_en_la_persona = async function (frm) {
	const documento = "dte_tipo_documento_identificacion";
	if (!frm.fields_dict[documento]) return;
	const r = await frappe.xcall("erpnext_dte_sv.personas.propuestas", { doc: frm.doc });
	const anteriores = frm.__dte_propuestos || {};
	frm.__dte_propuestos = r.propuestos;
	frm.__dte_pregunta = r.pregunta;
	frm.doc.__dte_pide_actividad = r.pide_actividad;
	frm.doc.__dte_ofrece_mandante = r.ofrece_mandante;
	for (const c of ["dte_actividad_texto", "dte_es_mandante"]) frm.refresh_field(c);
	if (frm.doctype === "Supplier") erpnext_dte_sv.mostrar_renta_del_proveedor(frm, r);
	const cambios = {};
	for (const [campo, propuesto] of Object.entries(r.propuestos)) {
		const anterior = anteriores[campo];
		// Se propone en un registro nuevo y cuando cambia la propuesta, solo si nadie eligió otro valor a mano.
		const sin_tocar = !frm.doc[campo] || frm.doc[campo] === anterior;
		const cambio = anterior === undefined ? frm.is_new() : anterior !== propuesto;
		if (propuesto !== null && cambio && sin_tocar && (frm.doc[campo] || 0) !== propuesto) cambios[campo] = propuesto;
	}
	// Cada campo que cambia vuelve a pasar por aquí, con las demás propuestas y la advertencia al día.
	if (Object.keys(cambios).length) return frm.set_value(cambios);
	const ayuda = frm.doctype === "Supplier"
		? __("El número va en el campo de identificación fiscal («ID Fiscal») del proveedor.")
		: __("El número va en el campo de identificación fiscal («ID Fiscal») del cliente.");
	frm.set_df_property(documento, "description",
		r.advertencia ? `<span class="text-warning">${r.advertencia}</span>` : ayuda);
};

// Las casillas del paraíso fiscal y del convenio, según la dirección principal. r.renta falta si ninguna empresa calcula la renta.
erpnext_dte_sv.mostrar_renta_del_proveedor = function (frm, r) {
	const renta = r.renta || {};
	frm.doc.__dte_calcula_renta = !!r.renta;
	frm.doc.__dte_ofrece_paraiso = renta.ofrece_paraiso;
	frm.doc.__dte_convenio = renta.convenio;
	frm.doc.dte_paraiso_propuesto = renta.propuesto || 0;
	frm.set_df_property("dte_paraiso_fiscal", "description", [renta.razon, frm.__dte_ayuda_paraiso ??=
		frm.fields_dict.dte_paraiso_fiscal.df.description].filter(Boolean).map((t) => frappe.utils.escape_html(t)).join(". "));
	frm.set_df_property("dte_aplica_convenio", "label", __("Aplicar el convenio con {0}", [renta.convenio]));
	["dte_paraiso_fiscal", "dte_motivo_paraiso", "dte_aplica_convenio", "dte_certificado_residencia",
		"dte_certificado_emision", "dte_certificado_hasta", "dte_grupo_renta", "dte_asume_renta"].forEach((c) => frm.refresh_field(c));
};

erpnext_dte_sv.eventos_de_la_persona = {
	refresh(frm) {
		delete frm.__dte_propuestos; // el formulario se reutiliza entre registros
		erpnext_dte_sv.proponer_en_la_persona(frm);
	},
	dte_nrc: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
	dte_tipo_documento_identificacion: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
};
