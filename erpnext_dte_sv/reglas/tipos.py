"""El módulo de reglas de cada tipo de DTE que el conector emite. Todos tienen FIJOS, calcular(d), armar(d) y
error_cliente(v)."""

from erpnext_dte_sv.reglas import ccf, fe, nde, notas
from erpnext_dte_sv.reglas.configuracion import CREDITO_FISCAL, FACTURA, NOTA_CREDITO, NOTA_DEBITO

REGLAS = {FACTURA: fe, CREDITO_FISCAL: ccf, NOTA_CREDITO: notas, NOTA_DEBITO: nde}
