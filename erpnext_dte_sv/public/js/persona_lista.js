// Frappe traduce sin contexto la columna de la lista de clientes y de proveedores, donde «Company» saldría como en el resto
// del sistema: aquí se muestra «Persona jurídica» o «Persona natural».
for (const [doctype, campo] of Object.entries({ Customer: "customer_type", Supplier: "supplier_type" })) {
	const lista = frappe.listview_settings[doctype];
	if (lista) lista.formatters = { ...lista.formatters, [campo]: (valor) => (valor ? __(valor, null, doctype) : "") };
}
