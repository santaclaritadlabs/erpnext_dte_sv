frappe.ui.form.on("Customer", {
	setup(frm) {
		frappe.xcall("erpnext_dte_sv.eventos.tipos_configurados").then((tipos) => {
			frm.set_query("dte_tipo_dte_habitual", () => ({ filters: { name: ["in", tipos] } }));
			// Sin una empresa que emita DTE, el cliente no muestra la sección del MH.
			frm.toggle_display("dte_seccion", tipos.length > 0);
		});
	},
	refresh(frm) {
		delete frm.__dte_propuesto; // el formulario se reutiliza entre clientes
		dte_documento_del_cliente(frm);
	},
	customer_type: (frm) => dte_documento_del_cliente(frm),
	dte_nrc: (frm) => dte_documento_del_cliente(frm),
	customer_primary_address: (frm) => dte_documento_del_cliente(frm),
	dte_tipo_documento_identificacion: (frm) => dte_documento_del_cliente(frm),
});

// El tipo de documento que propone el servidor (reglas/formatos.py) y su advertencia, que no impide guardar.
async function dte_documento_del_cliente(frm) {
	const campo = "dte_tipo_documento_identificacion";
	if (!frm.fields_dict[campo]) return;
	const r = await frappe.xcall("erpnext_dte_sv.eventos.documento_del_cliente", { cliente: frm.doc });
	const anterior = frm.__dte_propuesto;
	frm.__dte_propuesto = r.propuesto;
	frm.doc.__dte_pide_actividad = r.pide_actividad;
	frm.doc.__dte_ofrece_mandante = r.ofrece_mandante;
	for (const c of ["dte_actividad_texto", "dte_es_mandante"]) frm.refresh_field(c);
	// Se propone en un cliente nuevo y cuando cambia la propuesta, solo si nadie eligió otro tipo a mano.
	const sin_tocar = !frm.doc[campo] || frm.doc[campo] === anterior;
	const cambio = anterior === undefined ? frm.is_new() : anterior !== r.propuesto;
	if (r.propuesto && cambio && sin_tocar && frm.doc[campo] !== r.propuesto) {
		return frm.set_value(campo, r.propuesto); // vuelve a pasar por aquí, con la advertencia al día
	}
	frm.set_df_property(campo, "description", r.advertencia
		? `<span class="text-warning">${r.advertencia}</span>`
		: __("El número va en el campo de identificación fiscal (Tax ID) del cliente."));
}
