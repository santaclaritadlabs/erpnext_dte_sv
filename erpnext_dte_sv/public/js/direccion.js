// En El Salvador, la ciudad, el municipio y el departamento salen del distrito. El identificador de cada uno lleva el de sus padres
// («01-14» es un municipio de 01, «01-14-02» un distrito de 01-14).
const dte_partes_del_pais = (frm) => frm.toggle_display(["county", "state"], frm.doc.country !== "El Salvador");

frappe.ui.form.on("Address", {
	refresh: dte_partes_del_pais,
	country: dte_partes_del_pais,
	async dte_distrito(frm) {
		const d = frm.doc.dte_distrito || "";
		const [municipio, departamento] = [d.slice(0, 5), d.slice(0, 2)];
		// Con el nombre ya cargado, los dos campos lo muestran en vez del código.
		if (d) await Promise.all([
			frappe.utils.fetch_link_title("Municipio MH", municipio), frappe.utils.fetch_link_title("Departamento MH", departamento)]);
		if ((frm.doc.dte_distrito || "") !== d) return;
		frm.set_value({ dte_municipio: municipio, dte_departamento: departamento });
		erpnext_dte_sv.ciudad_del_distrito(frm, frm.doc);
	},
});
