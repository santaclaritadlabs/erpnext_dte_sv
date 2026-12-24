frappe.query_reports["Asuntos por atender"] = { filters: [{ fieldname: "empresa", label: "Empresa", fieldtype: "Link", options: "Emisor DTE", reqd: 1,
			default: localStorage.getItem("dte_empresa") || Object.keys(frappe.boot.dte_emisores || {})[0] }] };
