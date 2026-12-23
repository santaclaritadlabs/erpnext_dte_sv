frappe.query_reports["Renta retenida por clientes"] = {
	filters: [
		{ fieldname: "company", label: __("Empresa"), fieldtype: "Link", options: "Company", reqd: 1, default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "from_date", label: __("Desde"), fieldtype: "Date", reqd: 1, default: `${frappe.datetime.get_today().slice(0, 4)}-01-01` },
		{ fieldname: "to_date", label: __("Hasta"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() },
		{ fieldname: "customer", label: __("Cliente"), fieldtype: "Link", options: "Customer" },
		{ fieldname: "sin_constancia", label: __("Sin constancia"), fieldtype: "Check" },
	],
	formatter(value, row, column, data, default_formatter) {
		if (column.fieldname !== "constancia" || !data) return default_formatter(value, row, column, data);
		if (!data.pago) return "";
		if (!data.constancia) return `<span class="text-danger">${__("Falta")}</span>`;
		return `<a href="${encodeURI(data.constancia)}" target="_blank" rel="noopener">${__("Abrir")}</a>`;
	},
};
