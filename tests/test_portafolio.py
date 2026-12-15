# tests/test_portafolio.py
# Pruebas de finanzas/portafolio.py: limpieza del editor, valoración y simulador de compra.
import pandas as pd
import pytest

from finanzas import portafolio as pf


def _compras():
    return pd.DataFrame({
        'Ticker': [' voo ', 'VOO', 'AAPL', '', 'MSFT'],
        'Fecha': ['2024-01-10', '2025-03-01', '2024-06-01', '2024-01-01', '2024-01-01'],
        'Precio_Compra': [400.0, 500.0, 200.0, 10.0, 0.0],
        'Cantidad': [1.0, 1.0, 5.0, 1.0, 3.0],
    })


def test_limpiar_descarta_filas_incompletas_y_normaliza_tickers():
    limpias = pf.limpiar_posiciones(_compras())
    # Se descartan la fila sin ticker y la de precio 0
    assert limpias['Ticker'].tolist() == ['VOO', 'VOO', 'AAPL']


def test_valoracion_y_resumen_por_ticker():
    lotes = pf.valorar_lotes(_compras(), {'VOO': 600.0, 'AAPL': 180.0})
    resumen = pf.resumir_por_ticker(lotes).set_index('Ticker')
    assert resumen.loc['VOO', 'Cantidad'] == 2
    assert resumen.loc['VOO', 'Precio_Promedio'] == pytest.approx(450.0)
    assert resumen.loc['VOO', 'Ganancia_USD'] == pytest.approx(300.0)
    assert resumen.loc['AAPL', 'Ganancia_USD'] == pytest.approx(-100.0)
    assert resumen['Peso_%'].sum() == pytest.approx(100.0)


def test_totales_ignoran_tickers_sin_precio():
    lotes = pf.valorar_lotes(_compras(), {'VOO': 600.0})
    t = pf.totales(lotes)
    assert t['sin_precio'] == ['AAPL']
    assert t['costo'] == pytest.approx(900.0)
    assert t['ganancia'] == pytest.approx(300.0)


def test_simular_compra_con_variacion():
    lotes = pf.valorar_lotes(_compras(), {'VOO': 600.0, 'AAPL': 180.0})
    sim = pf.simular_compra(lotes, 'aapl', cantidad=5, precio=180.0, variacion_pct=10)
    assert sim['ticker'] == 'AAPL'
    assert sim['monto'] == pytest.approx(900.0)
    assert sim['ganancia_compra'] == pytest.approx(90.0)
    # Con la compra hay 10 AAPL a precio promedio (1000 + 900) / 10
    assert sim['con_compra']['cantidad_ticker'] == 10
    assert sim['con_compra']['precio_promedio_ticker'] == pytest.approx(190.0)


def test_simular_compra_sin_cartera():
    sim = pf.simular_compra(pf.valorar_lotes(None, {}), 'SPY', cantidad=2, precio=100.0)
    assert sim['sin_compra']['valor'] == 0
    assert sim['con_compra']['peso_ticker_pct'] == pytest.approx(100.0)


def _cartera():
    return pf.limpiar_posiciones(pd.DataFrame({
        'Ticker': ['VOO', 'AAPL', 'VOO', 'VOO'],
        'Fecha': ['2025-03-01', '2024-06-01', '2024-01-10', None],
        'Precio_Compra': [500.0, 200.0, 400.0, 450.0],
        'Cantidad': [2.0, 5.0, 3.0, 1.0],
    }))


def test_venta_fifo_parte_compras():
    # FIFO: primero la compra de 2024-01-10 (3 a 400), luego la de 2025-03-01 (2 a 500)
    restantes, ventas = pf.registrar_venta(_cartera(), 'voo', 4, 600.0, '2026-11-20')
    assert ventas['Precio_Compra'].tolist() == [400.0, 500.0]
    assert ventas['Cantidad'].tolist() == [3.0, 1.0]
    v = pf.valorar_ventas(ventas)
    assert v['Ganancia_USD'].sum() == pytest.approx(3 * 200 + 1 * 100)
    voo = restantes[restantes['Ticker'] == 'VOO']
    # Queda 1 de la compra de 2025 y la compra sin fecha completa; AAPL no se toca
    assert sorted(zip(voo['Precio_Compra'], voo['Cantidad'], strict=True)) == [(450.0, 1.0), (500.0, 1.0)]
    assert restantes[restantes['Ticker'] == 'AAPL']['Cantidad'].tolist() == [5.0]


def test_venta_de_compras_elegidas():
    cartera = _cartera()
    nueva = cartera.index[cartera['Precio_Compra'] == 500.0][0]
    restantes, ventas = pf.registrar_venta(cartera, 'VOO', 2, 450.0, '2026-11-20', lotes=[nueva])
    assert ventas['Precio_Compra'].tolist() == [500.0]
    assert pf.totales_ventas(ventas)['ganancia'] == pytest.approx(-100.0)
    assert 500.0 not in restantes['Precio_Compra'].tolist()   # la compra se vendió completa
    assert len(restantes) == 3


def test_venta_mayor_a_lo_disponible():
    with pytest.raises(ValueError, match='Solo tienes'):
        pf.registrar_venta(_cartera(), 'VOO', 7, 600.0, '2026-11-20')
    with pytest.raises(ValueError, match='Solo tienes'):
        pf.registrar_venta(_cartera(), 'MSFT', 1, 600.0, '2026-11-20')


def test_ventas_a_mano_y_totales():
    ventas = pd.DataFrame({
        'Ticker': ['nvda', 'TSLA', '', 'AMD'],
        'Fecha_Compra': ['2025-01-02', None, '2025-01-01', '2025-01-01'],
        'Precio_Compra': [100.0, 300.0, 10.0, 0.0],
        'Fecha_Venta': ['2026-11-25', '2026-11-25', '2026-11-25', '2026-11-25'],
        'Precio_Venta': [150.0, 240.0, 20.0, 50.0],
        'Cantidad': [10.0, 2.0, 1.0, 1.0],
    })
    v = pf.valorar_ventas(ventas)
    assert v['Ticker'].tolist() == ['NVDA', 'TSLA']           # sin ticker y sin precio de compra: fuera
    assert v['Dias'].iloc[0] == 692 and pd.isna(v['Dias'].iloc[1])
    t = pf.totales_ventas(ventas)
    assert t['ganancia'] == pytest.approx(500 - 120)
    assert (t['ganadoras'], t['perdedoras'], t['n_ventas']) == (1, 1, 2)
    assert pf.totales_ventas(pf.ventas_vacias())['ganancia'] == 0


def test_exposicion_de_un_fondo():
    # 90 % acciones (2/3 tecnología, 1/3 salud) y 10 % bonos
    r = pf.exposicion_fondo({'technology': 0.5, 'healthcare': 0.25, 'energy': 0.0},
                            {'stockPosition': 0.9, 'bondPosition': 0.1, 'cashPosition': -0.02})
    assert r == pytest.approx({'Tecnología': 0.6, 'Salud': 0.3, 'Bonos': 0.1})
    # Sin reparto de clases: todo lo que publica por sector, normalizado
    assert pf.exposicion_fondo({'financial_services': 2, 'real_estate': 2}) == \
        pytest.approx({'Financiero': 0.5, 'Bienes raíces': 0.5})
    assert pf.exposicion_fondo({}, {'bondPosition': 0.98, 'cashPosition': 0.02}) == \
        pytest.approx({'Bonos': 0.98, 'Efectivo': 0.02})
    assert pf.exposicion_fondo(None, None) == {}
    assert pf.nombre_sector('Financial Services') == pf.nombre_sector('financial_services') == 'Financiero'
    assert pf.nombre_sector('N/A') == pf.SIN_SECTOR and pf.nombre_sector('Cripto') == 'Cripto'


def test_pesos_por_sector():
    resumen = pd.DataFrame({'Ticker': ['VOO', 'MSFT', 'XYZ', 'ZZZ'],
                            'Valor_USD': [1000.0, 500.0, 500.0, float('nan')]})
    exposiciones = {'VOO': {'Tecnología': 0.3, 'Financiero': 0.7}, 'MSFT': {'Tecnología': 1.0}}
    r = pf.pesos_por_sector(resumen, exposiciones).set_index('Sector')
    assert r['Valor_USD'].to_dict() == pytest.approx({'Tecnología': 800, 'Financiero': 700, 'Sin dato': 500})
    assert r['Peso_%'].sum() == pytest.approx(100)
    assert r.loc['Tecnología', 'Tickers'] == 'MSFT, VOO'      # el que más aporta primero
    assert r.index[0] == 'Tecnología'
    assert pf.pesos_por_sector(resumen.iloc[3:], {}).empty


def test_ganancia_por_sector():
    resumen = pd.DataFrame({'Ticker': ['VOO', 'MSFT', 'XYZ', 'ZZZ'],
                            'Costo_USD': [800.0, 600.0, 400.0, 100.0],
                            'Valor_USD': [1000.0, 500.0, 500.0, float('nan')]})
    exposiciones = {'VOO': {'Tecnología': 0.25, 'Financiero': 0.75}, 'MSFT': {'Tecnología': 1.0}}
    r = pf.ganancia_por_sector(resumen, exposiciones).set_index('Sector')
    # Tecnología: VOO 200 → 250 (+50) y MSFT 600 → 500 (-100)
    assert r.loc['Tecnología', 'Ganancia_USD'] == pytest.approx(-50)
    assert r.loc['Tecnología', 'Ganancia_%'] == pytest.approx(-50 / 800 * 100)
    assert r.loc['Financiero', 'Ganancia_USD'] == pytest.approx(150)
    assert r.loc['Sin dato', 'Ganancia_USD'] == pytest.approx(100)     # XYZ; ZZZ no tiene precio
    # Los aportes suman la ganancia % de la cartera con precio: 200 / 1800
    assert r['Aporte_%'].sum() == pytest.approx(200 / 1800 * 100)
    assert r.index.tolist() == ['Financiero', 'Sin dato', 'Tecnología']
    assert r.loc['Tecnología', 'Tickers'] == 'MSFT, VOO'
    assert pf.ganancia_por_sector(resumen.iloc[3:], {}).empty
