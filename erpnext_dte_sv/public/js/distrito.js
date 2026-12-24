// El distrito en la dirección y en la creación rápida de una dirección, un cliente o un proveedor.
frappe.provide("erpnext_dte_sv");

// Propone la ciudad, si nadie escribió otra. formulario: el frm o el cuadro; doc: el registro que llena.
erpnext_dte_sv.ciudad_del_distrito = async function (formulario, doc) {
	const distrito = doc.dte_distrito;
	if (!distrito) return;
	const nombre = (await frappe.db.get_value("Distrito MH", distrito, "nombre")).message.nombre;
	if (doc.city && doc.city !== formulario.__dte_ciudad) return;
	formulario.__dte_ciudad = nombre;
	formulario.set_value("city", nombre);
};

{
	const al_elegir = (cuadro) => {
		cuadro.fields_dict.dte_distrito.df.onchange = () => erpnext_dte_sv.ciudad_del_distrito(cuadro, cuadro.doc);
	};
	for (const clase of ["AddressQuickEntryForm", "ContactAddressQuickEntryForm"]) {
		const cuadro = frappe.ui.form[clase].prototype;
		const dibujar = cuadro.render_dialog;
		cuadro.render_dialog = function () {
			dibujar.call(this);
			if (this.fields_dict.dte_distrito) al_elegir(this);
		};
	}
	// El cuadro del cliente y del proveedor pide el país al final: aquí va antes, porque de él depende el distrito.
	const persona = frappe.ui.form.ContactAddressQuickEntryForm.prototype;
	const campos = persona.get_variant_fields;
	persona.get_variant_fields = function () {
		const todos = campos.call(this);
		const pais = todos.find((c) => c.fieldname === "country_address");
		const otros = todos.filter((c) => c !== pais);
		const en_el_salvador = "doc.country_address=='El Salvador'";
		otros.find((c) => c.fieldname === "state").depends_on = `eval:!(${en_el_salvador})`;
		otros.splice(otros.findIndex((c) => c.fieldname === "city"), 0, pais, {
			label: __("Distrito"),
			fieldname: "dte_distrito",
			fieldtype: "Link",
			options: "Distrito MH",
			placeholder: __("Ej.: Apaneca"),
			link_filters: JSON.stringify([["Distrito MH", "vigente", "=", 1], ["Distrito MH", "codigo", "!=", "00"]]),
			depends_on: `eval:${en_el_salvador}`,
			mandatory_depends_on: `eval:${en_el_salvador}`,
		});
		return otros;
	};
}
