{% include "erpnext_dte_sv/public/js/registro.js" %}
{% include "erpnext_dte_sv/public/js/recibidos.js" %}

// Un documento recibido: solo se cambian el proveedor o cliente y los documentos enlazados.
frappe.ui.form.on("Documento Recibido", {
	setup(frm) {
		frm.set_query("documento", "enlaces", () => ({ filters: { company: frm.doc.empresa, docstatus: ["<", 2] } }));
	},
	refresh(frm) {
		const d = frm.doc, { se_enlaza_a, consulta, agregar_pdf, pasar_pdf, invalidado, evento } = d.__onload.recibido;
		frm.page.set_breadcrumbs([{ label: "Documentos recibidos", href: "/desk/documento-recibido/view/report" }, { label: d.numero || d.tipo }]);
		frm.attachments?.parent.hide();
		frm.fields_dict.enlaces.grid.update_docfield_property("documento_tipo", "options", se_enlaza_a);
		frm.fields_dict.enlaces.grid.update_docfield_property("documento_tipo", "default", se_enlaza_a[0]);
		const { grid } = frm.fields_dict.archivos;
		grid.get_docfield("nombre_original").in_list_view = 1;
		grid.reset_grid();
		erpnext_dte_sv.copiar_y_descargar(frm, ["numero", "codigo", "sello"]);
		if (consulta) frm.add_custom_button("Consultar en el MH", () => window.open(consulta, "_blank", "noopener"));
		if (d.estado === "Sin sello") frm.add_custom_button("Subir con sello", () =>
			erpnext_dte_sv.recibidos.con_sello(frm));
		if (agregar_pdf) frm.add_custom_button("Agregar PDF", () =>
			erpnext_dte_sv.recibidos.agregar_pdf(frm));
		if (pasar_pdf) frm.add_custom_button("Pasar PDF a otro DTE", () => erpnext_dte_sv.recibidos.pasar_pdf(frm));
		if (frappe.model.can_read("Bitacora DTE")) frm.add_custom_button("Ver bitácora", () =>
			frappe.set_route("List", "Bitacora DTE", "List", { detalle: ["like", `%"${d.name}"%`] }));
		if (invalidado) frm.set_intro(`${erpnext_dte_sv.enlace_al_registro("Documento Recibido", "Evento de Invalidación", evento)}. ${
			erpnext_dte_sv.escapar(invalidado)}`, "orange");
	},
});
