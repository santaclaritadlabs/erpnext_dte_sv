// Departamento, municipio y distrito del MH. El identificador de cada uno lleva el de sus padres
// («01-14» es un municipio de 01, «01-14-02» un distrito de 01-14): elegir el distrito completa el resto.
frappe.ui.form.on("Address", {
	setup(frm) {
		const vigentes = (extra) => ({ filters: { vigente: 1, codigo: ["!=", "00"], ...extra } });
		frm.set_query("dte_departamento", () => vigentes({}));
		frm.set_query("dte_municipio", () =>
			vigentes(frm.doc.dte_departamento ? { padre: frm.doc.dte_departamento } : {})
		);
		frm.set_query("dte_distrito", () =>
			vigentes(frm.doc.dte_municipio ? { padre: frm.doc.dte_municipio } : {})
		);
	},
	dte_departamento(frm) {
		const m = frm.doc.dte_municipio;
		if (m && !m.startsWith(`${frm.doc.dte_departamento}-`)) frm.set_value("dte_municipio", "");
	},
	dte_municipio(frm) {
		const m = frm.doc.dte_municipio;
		const d = frm.doc.dte_distrito;
		if (d && !d.startsWith(`${m}-`)) frm.set_value("dte_distrito", "");
		if (m && frm.doc.dte_departamento !== m.slice(0, 2)) frm.set_value("dte_departamento", m.slice(0, 2));
	},
	dte_distrito(frm) {
		const d = frm.doc.dte_distrito;
		if (d && frm.doc.dte_municipio !== d.slice(0, 5)) frm.set_value("dte_municipio", d.slice(0, 5));
	},
});
