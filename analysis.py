"""Hydrogen blending in a natural gas trigeneration system with photovoltaic generation:
a case study in Antalya, Türkiye. Complete analysis, in the order in which it is carried out.

    1  Demand         hourly electricity, heating and cooling demand of the hotel (EnergyPlus)
    2  Plant          hourly operation of the trigeneration plant and the load left to the grid
    3  Fuel           natural gas and hydrogen quantities for blending ratios of 0-20 vol%
    4  HOMER inputs   electrical and hydrogen load series for HOMER Pro
    5  HOMER models   model files of the five cases
    6  Evaluation     costs, net CO2 emissions, effect of hydrogen, sensitivity, result tables

Every stage is one function. Running the file runs the stages in order:

    python analysis.py           stages that need only Python (the included demand and HOMER results are used)
    python analysis.py --all     also the building simulation (EnergyPlus) and the HOMER Pro model files

Inputs and results are in the folder study/, one subfolder per stage.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent


# --------------------------------------------------------------------------------------------------
# 1.1 Building energy simulation
# Runs the DOE/PNNL Large Hotel prototype building in EnergyPlus with the Antalya TMYx weather file and writes the hourly electricity, heating and cooling demand of one year.
# --------------------------------------------------------------------------------------------------
def building_simulation(run=True):
    __file__ = str(ROOT / 'study/01_demand/analyze/building_simulation.py')
    __name__ = '__main__' if run else 'building_simulation'
    import csv
    import os
    import re
    import shutil
    import subprocess
    import sys
    import tempfile
    HERE = os.path.dirname(os.path.abspath(__file__))
    STEP0 = os.path.dirname(HERE)
    DATA = os.path.join(STEP0, 'data')
    STANDARD = os.environ.get('HOTEL_STD', '2022')
    IDF = os.path.join(DATA, f'ASHRAE901_HotelLarge_STD{STANDARD}_Tampa.idf')
    EPW = os.path.join(DATA, 'TUR_AL_Antalya.AP.173000_TMYx.2009-2023.epw')
    EP26 = 'C:\\EnergyPlusV26-1-0'
    EP22 = os.path.join(tempfile.gettempdir(), 'ep', 'EnergyPlus-22.1.0-4a18f3e098-Windows-x86_64')
    CHAIN = ['V22-1-0-to-V22-2-0', 'V22-2-0-to-V23-1-0', 'V23-1-0-to-V23-2-0', 'V23-2-0-to-V24-1-0', 'V24-1-0-to-V24-2-0', 'V24-2-0-to-V25-1-0', 'V25-1-0-to-V25-2-0', 'V25-2-0-to-V26-1-0']
    METERS = ['Electricity:Facility', 'NaturalGas:Facility', 'Heating:NaturalGas', 'WaterSystems:NaturalGas', 'InteriorEquipment:NaturalGas', 'Cooling:Electricity', 'Heating:Electricity', 'Fans:Electricity', 'InteriorLights:Electricity', 'InteriorEquipment:Electricity', 'Cooling:EnergyTransfer', 'Chillers:EnergyTransfer']

    def localise_calendar(text):
        text, n_dst = re.subn('\\n\\s*RunPeriodControl:DaylightSavingTime,[^;]*;', '\n', text)
        text, n_hol = re.subn('\\n\\s*RunPeriodControl:SpecialDays,[^;]*;', '\n', text)
        text, n_dow = re.subn('\\b\\w+day,(\\s*!- Day of Week for Start Day)', 'Thursday,\\1', text)
        if n_dst != 1 or n_hol == 0 or n_dow != 1:
            raise SystemExit(f'takvim duzeltmesi beklenmedik: yaz saati {n_dst}, tatil {n_hol}, baslangic gunu {n_dow}')
        print(f'  takvim: yaz saati kaldirildi, {n_hol} ABD tatili kaldirildi, baslangic gunu persembe')
        return text

    def build_idf(work, name='antalya_hotel.idf'):
        text = localise_calendar(open(IDF, encoding='utf-8', errors='replace').read())
        block = ['', '!- Facility meters appended for this study; calendar localised (localise_calendar).']
        for m in METERS:
            block.append(f'Output:Meter,\n    {m},\n    Hourly;\n')
        out = os.path.join(work, name)
        open(out, 'w', encoding='utf-8').write(text + '\n'.join(block))
        return out

    def upgrade(idf):
        tooldir = os.path.join(EP26, 'PreProcess', 'IDFVersionUpdater')
        for step in CHAIN:
            exe = os.path.join(tooldir, f'Transition-{step}.exe')
            r = subprocess.run([exe, idf], cwd=tooldir, capture_output=True, timeout=600)
            if r.returncode != 0:
                raise SystemExit(f'donusum basarisiz: {step}')
            print(f'    {step}')
        for ext in ('.idfold', '.idfnew', '.VCpErr'):
            for f in os.listdir(os.path.dirname(idf)):
                if f.endswith(ext):
                    os.remove(os.path.join(os.path.dirname(idf), f))
        return idf

    def run(root, idf, work):
        exe = os.path.join(root, 'energyplus.exe')
        r = subprocess.run([exe, '-w', EPW, '-d', work, idf], capture_output=True, timeout=3600)
        err = os.path.join(work, 'eplusout.err')
        fatal = []
        if os.path.isfile(err):
            fatal = [l.strip() for l in open(err, encoding='utf-8', errors='replace') if '** Fatal' in l]
        mtr = os.path.join(work, 'eplusout.mtr')
        if fatal or not os.path.isfile(mtr):
            for l in fatal[:4]:
                print('     ', l[:150])
            raise SystemExit('kosum basarisiz: ' + work)
        return mtr

    def read_mtr(path):
        ids, series, cur = ({}, {}, None)
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.rstrip('\n')
                if cur is None:
                    if line.startswith('End of Data Dictionary'):
                        cur = True
                        continue
                    m = re.match('^(\\d+),\\d+,([^\\[]+)\\[([^\\]]*)\\]', line)
                    if m and m.group(2).strip() in METERS:
                        ids[m.group(1)] = m.group(2).strip()
                        series[m.group(2).strip()] = []
                    continue
                i = line.find(',')
                if i < 0:
                    continue
                key = line[:i]
                if key in ids:
                    series[ids[key]].append(float(line[i + 1:].split(',')[0]) / 3600000.0)
        return series

    def summarise(series, label):
        print(f'\n  {label}')
        for name in METERS:
            v = series.get(name, [])
            if not v:
                continue
            print(f'    {name:32s} ort {sum(v) / len(v):8.1f} kW  tepe {max(v):8.1f}  yillik {sum(v) / 1000:8.1f} MWh  ({len(v)} saat)')

    def write_csv(series):
        names = [m for m in METERS if series.get(m)]
        n = len(series[names[0]])
        out = os.path.join(DATA, f'antalya_large_hotel_8760h_STD{STANDARD}.csv')
        with open(out, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['Hour'] + [x + '_kW' for x in names])
            for h in range(n):
                w.writerow([h + 1] + [f'{series[x][h]:.4f}' for x in names])
        print(f'\n  yazildi: {out}  ({n} satir, {len(names)} sayac)')
        return out

    def main():
        compare = '--compare' in sys.argv
        for p in (IDF, EPW):
            if not os.path.isfile(p):
                raise SystemExit('eksik girdi: ' + p)
        work = os.path.join(tempfile.gettempdir(), 'ep_antalya')
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
        print(f'ASHRAE 90.1-{STANDARD} / iklim bolgesi 2A / Antalya TMYx  —  EnergyPlus 26.1')
        idf26 = build_idf(work, 'hotel_26.idf')
        print('  surum donusumu 22.1 -> 26.1:')
        upgrade(idf26)
        w26 = os.path.join(work, 'run26')
        os.makedirs(w26)
        s26 = read_mtr(run(EP26, idf26, w26))
        summarise(s26, 'EnergyPlus 26.1')
        if compare and os.path.isdir(EP22):
            idf22 = build_idf(work, 'hotel_22.idf')
            w22 = os.path.join(work, 'run22')
            os.makedirs(w22)
            s22 = read_mtr(run(EP22, idf22, w22))
            summarise(s22, 'EnergyPlus 22.1 (donusumsuz, yayimlandigi surum)')
            print('\n  SURUM FARKI (yillik MWh)')
            for m in METERS:
                a, b = (s26.get(m), s22.get(m))
                if a and b:
                    ta, tb = (sum(a) / 1000, sum(b) / 1000)
                    d = 100 * (ta - tb) / tb if tb else 0
                    print(f'    {m:32s} 26.1 {ta:8.1f}   22.1 {tb:8.1f}   fark {d:+6.2f}%')
        write_csv(s26)
        shutil.copy2(os.path.join(w26, 'eplusout.err'), os.path.join(DATA, f'eplusout_STD{STANDARD}.err'))
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 1.2 Weather resources
# Writes the solar irradiance and air temperature series of the weather file in the form read by HOMER Pro.
# --------------------------------------------------------------------------------------------------
def weather_resources(run=True):
    __file__ = str(ROOT / 'study/01_demand/analyze/weather_resources.py')
    __name__ = '__main__' if run else 'weather_resources'
    import csv
    import os
    import numpy as np
    HERE = os.path.dirname(os.path.abspath(__file__))
    STEP0 = os.path.dirname(HERE)
    DATA = os.path.join(STEP0, 'data')
    EPW = os.path.join(DATA, 'TUR_AL_Antalya.AP.173000_TMYx.2009-2023.epw')
    DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

    def read_epw():
        head = open(EPW, encoding='utf-8', errors='replace').readline().split(',')
        rows = [l.split(',') for l in open(EPW, encoding='utf-8', errors='replace').read().splitlines()[8:]]
        mon = np.array([int(r[1]) for r in rows])
        temp = np.array([float(r[6]) for r in rows])
        ghi_kw = np.array([float(r[13]) for r in rows]) / 1000.0
        return (head, mon, temp, ghi_kw)

    def write(path, values, label):
        with open(path, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            for v in values:
                w.writerow([f'{v:.4f}'])
        print(f'  {label:26s} {len(values)} satir -> {os.path.basename(path)}')

    def main():
        head, mon, temp, ghi = read_epw()
        print(f'kaynak: {os.path.basename(EPW)}')
        print(f'istasyon: {head[1]}, {head[6]} N, {head[7]} E, {head[9]} m\n')
        os.makedirs(DATA, exist_ok=True)
        write(os.path.join(DATA, 'homer_solar_ghi_tmyx.csv'), ghi, 'global isinim (kW/m2)')
        write(os.path.join(DATA, 'homer_temperature_tmyx.csv'), temp, 'sicaklik (C)')
        print("\nICE AKTARMADAN SONRA HOMER'DE GORULMESI GEREKEN DEGERLER")
        print(f'  yillik ortalama isinim   : {ghi.sum() / 365:.3f} kWh/m2/gun')
        print(f'  yillik ortalama sicaklik : {temp.mean():.2f} C')
        print('\n  aylik ortalamalar')
        print('        ' + ''.join((f'{m:>7s}' for m in MONTHS)))
        g = [ghi[mon == m + 1].sum() / DAYS[m] for m in range(12)]
        t = [temp[mon == m + 1].mean() for m in range(12)]
        print('  GHI ' + ''.join((f'{v:7.2f}' for v in g)))
        print('  T   ' + ''.join((f'{v:7.2f}' for v in t)))
        print('\n  (HOMER bu degerleri gosteriyorsa ice aktarma dogru yapilmistir)')
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 1.3 Figure: site climate
# Plots the hourly and monthly solar irradiance and air temperature of the site.
# --------------------------------------------------------------------------------------------------
def site_climate_figure(run=True):
    __file__ = str(ROOT / 'study/01_demand/analyze/site_climate_figure.py')
    __name__ = '__main__' if run else 'site_climate_figure'
    import csv
    import os
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    HERE = os.path.dirname(os.path.abspath(__file__))
    STEP0 = os.path.dirname(HERE)
    DATA = os.path.join(STEP0, 'data')
    OUT = os.path.join(STEP0, 'output')
    EPW = os.path.join(DATA, 'TUR_AL_Antalya.AP.173000_TMYx.2009-2023.epw')
    SOLAR_CONSTANT = 1.367
    REP_DAY = [17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344]
    DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    FIG_W_IN = 7.0
    TITLE_PT, LABEL_PT, TICK_PT, LEG_PT = (10.0, 9.0, 8.0, 8.0)
    C_K, C_G, C_T = ('#E8A33D', '#1F2A6E', '#E8291C')

    def extraterrestrial_daily(lat_deg, doy):
        phi = np.radians(lat_deg)
        e0 = 1 + 0.033 * np.cos(np.radians(360 * doy / 365))
        delta = np.radians(23.45 * np.sin(np.radians(360 * (284 + doy) / 365)))
        omega = np.arccos(np.clip(-np.tan(phi) * np.tan(delta), -1, 1))
        return 24 / np.pi * SOLAR_CONSTANT * e0 * (np.cos(phi) * np.cos(delta) * np.sin(omega) + omega * np.sin(phi) * np.sin(delta))

    def read_epw():
        head = open(EPW, encoding='utf-8', errors='replace').readline().split(',')
        rows = [l.split(',') for l in open(EPW, encoding='utf-8', errors='replace').read().splitlines()[8:]]
        mon = np.array([int(r[1]) for r in rows])
        temp = np.array([float(r[6]) for r in rows])
        ghi = np.array([float(r[13]) for r in rows])
        t = np.array([temp[mon == m].mean() for m in range(1, 13)])
        g = np.array([ghi[mon == m].sum() / 1000 / DAYS[m - 1] for m in range(1, 13)])
        hdd = np.maximum(18.3 - temp.reshape(-1, 24).mean(axis=1), 0).sum()
        cdd = np.maximum(temp.reshape(-1, 24).mean(axis=1) - 10, 0).sum()
        return (float(head[6]), float(head[7]), float(head[9]), t, g, hdd, cdd, temp, ghi / 1000.0)

    def hourly_panel(ax, temp_h, ghi_h):
        hours = np.arange(len(ghi_h))
        starts = np.cumsum([0] + DAYS[:-1]) * 24
        ax.plot(hours, ghi_h, color=C_G, linewidth=0.22, label='Global irradiance')
        ax.set_ylabel('Global irradiance (kW/m$^2$)', color=C_G, fontsize=LABEL_PT)
        ax.set_ylim(0, max(1.15, ghi_h.max() * 1.05))
        ax.tick_params(axis='y', labelcolor=C_G, labelsize=TICK_PT)
        ax.set_xlim(0, len(ghi_h))
        ax.set_xticks(starts + np.array(DAYS) * 12)
        ax.set_xticklabels(MONTHS, fontsize=TICK_PT)
        for b in starts[1:]:
            ax.axvline(b, color='0.88', linewidth=0.5, zorder=0)
        ax.grid(False)
        a2 = ax.twinx()
        a2.plot(hours, temp_h, color=C_T, linewidth=0.25, label='Temperature')
        a2.set_ylabel('Temperature ($^\\circ$C)', color=C_T, fontsize=LABEL_PT)
        a2.set_ylim(min(0, temp_h.min() - 2), temp_h.max() + 2)
        a2.tick_params(axis='y', labelcolor=C_T, labelsize=TICK_PT)
        a2.grid(False)
        h = [q for a in (ax, a2) for q in a.get_legend_handles_labels()[0]]
        l = [q for a in (ax, a2) for q in a.get_legend_handles_labels()[1]]
        leg = ax.legend(h, l, loc='upper left', fontsize=LEG_PT, framealpha=0.95)
        for line in leg.get_lines():
            line.set_linewidth(1.6)
        ax.set_title('(a) Hourly data supplied to EnergyPlus', fontsize=TITLE_PT, fontweight='bold')

    def monthly_panel(ax, kt, ghi, temp):
        x = np.arange(12)
        w = 0.38
        gap = 0.05
        off = (w + gap) / 2
        ax.bar(x - off, ghi, w, facecolor=C_G, edgecolor=C_G, linewidth=1.1, label='Global irradiation')
        ax.set_ylabel('Global irradiation (kWh/m$^2$/day)', color=C_G, fontsize=LABEL_PT)
        ax.set_ylim(0, 11)
        ax.tick_params(axis='y', labelcolor=C_G, labelsize=TICK_PT)
        ax.set_xticks(x)
        ax.set_xticklabels(MONTHS, fontsize=TICK_PT)
        ax.set_xlabel('Months', fontsize=LABEL_PT)
        ax.grid(False)
        a2 = ax.twinx()
        a2.bar(x + off, temp, w, facecolor='none', edgecolor=C_T, linewidth=1.1, hatch='//', label='Temperature')
        a2.set_ylabel('Temperature ($^\\circ$C)', color=C_T, fontsize=LABEL_PT)
        a2.set_ylim(0, 45)
        a2.tick_params(axis='y', labelcolor=C_T, labelsize=TICK_PT)
        a2.grid(False)
        a3 = ax.twinx()
        a3.spines['right'].set_position(('outward', 46))
        a3.plot(x, kt, color=C_K, marker='o', markersize=3.5, linewidth=1.6, label='Clearness index')
        a3.set_ylabel('Clearness index', color=C_K, fontsize=LABEL_PT)
        a3.set_ylim(0, 1.0)
        a3.tick_params(axis='y', labelcolor=C_K, labelsize=TICK_PT)
        a3.grid(False)
        h = [q for s in (ax, a2, a3) for q in s.get_legend_handles_labels()[0]]
        l = [q for s in (ax, a2, a3) for q in s.get_legend_handles_labels()[1]]
        ax.legend(h, l, loc='upper left', fontsize=LEG_PT, framealpha=0.95)
        ax.set_title('(b) Monthly summary', fontsize=TITLE_PT, fontweight='bold')

    def plot(kt, ghi, temp, temp_h, ghi_h, path):
        fig, ax = plt.subplots(2, 1, figsize=(FIG_W_IN, 5.6), constrained_layout=True)
        hourly_panel(ax[0], temp_h, ghi_h)
        monthly_panel(ax[1], kt, ghi, temp)
        plt.savefig(path, dpi=300, bbox_inches='tight')
        plt.close()
        return path

    def main():
        lat, lon, elev, temp, ghi, hdd, cdd, temp_h, ghi_h = read_epw()
        kt = np.array([ghi[m] / extraterrestrial_daily(lat, REP_DAY[m]) for m in range(12)])
        print(f'Antalya Havalimani (WMO 17300)  {lat:.3f} N, {lon:.3f} E, {elev:.0f} m')
        print(f'TMYx 2009-2023   HDD18.3 = {hdd:.0f}   CDD10 = {cdd:.0f}\n')
        print('Ay    GHI    KT      T(C)')
        for m in range(12):
            print(f'{MONTHS[m]}  {ghi[m]:6.2f}  {kt[m]:.3f}  {temp[m]:6.2f}')
        print(f'\nyillik {ghi.mean():6.2f}  {kt.mean():.3f}  {temp.mean():6.2f}')
        os.makedirs(DATA, exist_ok=True)
        os.makedirs(OUT, exist_ok=True)
        p = os.path.join(DATA, 'antalya_tmyx_monthly.csv')
        with open(p, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['Month', 'GHI_kWh_m2_day', 'ClearnessIndex', 'Temperature_C'])
            for m in range(12):
                w.writerow([MONTHS[m], f'{ghi[m]:.2f}', f'{kt[m]:.3f}', f'{temp[m]:.2f}'])
        print('\nCSV   :', p)
        print('Grafik:', plot(kt, ghi, temp, temp_h, ghi_h, os.path.join(OUT, 'step0_site_climate.png')))
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 1.4 Figures: demand
# Plots the simulated demand by end use, by month and by hour of the day, and its daily, weekly, monthly and seasonal patterns.
# --------------------------------------------------------------------------------------------------
def demand_figures(run=True):
    __file__ = str(ROOT / 'study/01_demand/analyze/demand_figures.py')
    __name__ = '__main__' if run else 'demand_figures'
    import os
    import re
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd
    HERE = os.path.dirname(os.path.abspath(__file__))
    STEP0 = os.path.dirname(HERE)
    DATA = os.path.join(STEP0, 'data')
    OUT = os.path.join(STEP0, 'output')
    STANDARD = os.environ.get('HOTEL_STD', '2022')
    CSV = os.path.join(DATA, f'antalya_large_hotel_8760h_STD{STANDARD}.csv')
    IDF = os.path.join(DATA, f'ASHRAE901_HotelLarge_STD{STANDARD}_Tampa.idf')
    CHP_EL, CHP_TH = (160.0, 172.0)
    CHILLER_CO = 70.3
    DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    SEASONS = [('Winter', [11, 0, 1]), ('Spring', [2, 3, 4]), ('Summer', [5, 6, 7]), ('Autumn', [8, 9, 10])]
    FIG_W_IN = 7.0
    TITLE_PT, LABEL_PT, TICK_PT, LEG_PT = (10.0, 9.0, 8.0, 7.5)
    BREAKDOWN_TEXT = dict(fontsize=LABEL_PT, fontweight='normal')
    C_EL, C_TH, C_CO = ('#2E75B6', '#C0392B', '#16A085')
    E_SUB, TH_SUB = ('$_\\mathrm{e}$', '$_\\mathrm{th}$')
    EL_PARTS = [('Cooling:Electricity_kW', 'Cooling (electric chiller)', '#5DADE2'), ('Fans:Electricity_kW', 'Fans', '#48C9B0'), ('InteriorLights:Electricity_kW', 'Lighting', '#F4D03F'), ('InteriorEquipment:Electricity_kW', 'Equipment', '#AF7AC5')]
    EL_OTHER = ('other_el', 'Other: pumps, ext. lighting, lifts', '#95A5A6')
    TH_PARTS = [('heating', 'Space heating', '#E74C3C'), ('dhw', 'Domestic hot water', '#F5B041')]

    def efficiencies():
        t = open(IDF, encoding='utf-8', errors='replace').read()
        boiler = dhw = None
        for m in re.finditer('(Boiler:HotWater|WaterHeater:Mixed),\\s*\\n\\s*([^,\\n]+),', t):
            blk = t[m.start():t.find(';', m.start())]
            eff = re.findall('([\\d.]+),\\s*!-\\s*(?:Nominal|Heater) Thermal Efficiency', blk)
            fuel = re.findall('(\\w+),\\s*!-\\s*(?:Fuel Type|Heater Fuel Type)', blk)
            if not eff or not fuel or 'natural' not in fuel[0].lower():
                continue
            if m.group(1) == 'Boiler:HotWater':
                boiler = float(eff[0])
            elif dhw is None:
                dhw = float(eff[0])
        return (boiler or 0.8, dhw or 0.95)

    def load():
        d = pd.read_csv(CSV)
        eb, ed = efficiencies()
        print(f'  modelden okunan verimler: kazan {eb}, sicak su {ed}')
        d['heating'] = d['Heating:NaturalGas_kW'] * eb
        d['dhw'] = d['WaterSystems:NaturalGas_kW'] * ed
        d['thermal'] = d['heating'] + d['dhw']
        d['electric'] = d['Electricity:Facility_kW']
        d['electric_net'] = d['electric'] - d['Cooling:Electricity_kW']
        d['cooling'] = d['Chillers:EnergyTransfer_kW']
        named = sum((d[c] for c, _, _ in EL_PARTS))
        d['other_el'] = (d['electric'] - named).clip(lower=0)
        return d

    def month_index():
        return np.repeat(np.arange(12), np.array(DAYS) * 24)
    INSIDE_LEG_PT = 6.3

    def inside_legend(ax, top, total):
        rows = len(ax.get_legend_handles_labels()[0]) + (1 if total else 0)
        frac = min(0.6, (rows * 0.125 + 0.2) / 2.45)
        ax.set_ylim(0, top / (1.0 - frac))
        lg = ax.legend(fontsize=INSIDE_LEG_PT, ncol=1, loc='upper left', framealpha=0.95, title=total, handlelength=1.2, handletextpad=0.5, borderaxespad=0.4, labelspacing=0.3)
        if total:
            lg.get_title().set_fontsize(INSIDE_LEG_PT)
            lg.set_alignment('left')

    def stack_month(ax, d, parts, extra, title, ylab, total=None):
        m = month_index()
        x = np.arange(12)
        bottom = np.zeros(12)
        for col, lab, colr in parts:
            v = d[col].groupby(m).mean().values
            ax.bar(x, v, 0.72, bottom=bottom, label=lab, color=colr, edgecolor='white', linewidth=0.4)
            bottom += v
        if extra is not None:
            v = d[extra[0]].groupby(m).mean().values
            ax.bar(x, v, 0.72, bottom=bottom, label=extra[1], color=extra[2], edgecolor='white', linewidth=0.4)
            bottom += v
        ax.set_xticks(x)
        ax.set_xticklabels(MONTHS, fontsize=TICK_PT, rotation=45)
        ax.set_ylabel(ylab, **BREAKDOWN_TEXT)
        ax.set_title(title, **BREAKDOWN_TEXT)
        ax.tick_params(axis='y', labelsize=TICK_PT)
        inside_legend(ax, bottom.max(), total)
        ax.grid(True, axis='y', alpha=0.3)

    def stack_day(ax, d, parts, extra, title, ylab, total=None):
        h = np.arange(len(d)) % 24
        x = np.arange(24)
        bottom = np.zeros(24)
        for col, lab, colr in parts:
            v = d[col].groupby(h).mean().values
            ax.bar(x, v, 0.86, bottom=bottom, label=lab, color=colr, edgecolor='white', linewidth=0.3)
            bottom += v
        if extra is not None:
            v = d[extra[0]].groupby(h).mean().values
            ax.bar(x, v, 0.86, bottom=bottom, label=extra[1], color=extra[2], edgecolor='white', linewidth=0.3)
            bottom += v
        ax.set_xticks(range(0, 24, 4))
        ax.set_xlabel('Hour of the day', **BREAKDOWN_TEXT)
        ax.set_ylabel(ylab, **BREAKDOWN_TEXT)
        ax.set_title(title, **BREAKDOWN_TEXT)
        ax.tick_params(labelsize=TICK_PT)
        inside_legend(ax, bottom.max(), total)
        ax.grid(True, axis='y', alpha=0.3)

    def with_totals(d, parts, total, sub):
        out = []
        for col, lab, colr in parts:
            mwh = d[col].sum() / 1000.0
            out.append((col, f'{lab} ({mwh:,.0f} MWh{sub}, {100 * d[col].sum() / total:.1f}%)', colr))
        return out

    def breakdown(d):
        el_tot, th_tot = (d['electric'].sum(), d['thermal'].sum())
        el_parts = with_totals(d, EL_PARTS, el_tot, E_SUB)
        el_other = with_totals(d, [EL_OTHER], el_tot, E_SUB)[0]
        th_parts = with_totals(d, TH_PARTS, th_tot, TH_SUB)
        el_total = f'Total: {el_tot / 1000:,.0f} MWh{E_SUB}/yr'
        th_total = f'Total: {th_tot / 1000:,.0f} MWh{TH_SUB}/yr'
        fig, ax = plt.subplots(2, 2, figsize=(FIG_W_IN, 6.6), constrained_layout=True)
        stack_month(ax[0, 0], d, el_parts, el_other, 'Electricity, monthly average', 'Electrical demand (kW$_\\mathrm{e}$)', el_total)
        stack_month(ax[0, 1], d, th_parts, None, 'Heat delivered, monthly average', 'Heating demand (kW$_\\mathrm{th}$)', th_total)
        stack_day(ax[1, 0], d, el_parts, el_other, 'Electricity, average day', 'Electrical demand (kW$_\\mathrm{e}$)', el_total)
        stack_day(ax[1, 1], d, th_parts, None, 'Heat delivered, average day', 'Heating demand (kW$_\\mathrm{th}$)', th_total)
        p = os.path.join(OUT, 'step0_demand_breakdown.png')
        plt.savefig(p, dpi=300, bbox_inches='tight')
        plt.close()
        return p
    FIRST_MONDAY = 4

    def typical_week(x):
        best, bd = (None, 1e+18)
        for start in range(FIRST_MONDAY * 24, 8760 - 168 + 1, 168):
            w = x[start:start + 168]
            diff = abs(w.mean() - x.mean())
            if diff < bd:
                best, bd = (start, diff)
        return best

    def patterns(d):
        el, th = (d['electric_net'].values, d['thermal'].values)
        co = d['cooling'].values
        fig, ax = plt.subplots(3, 3, figsize=(FIG_W_IN, 8.0), constrained_layout=True)
        for col, (x, colr, name, sub, cap, cap_c, cap_lab) in enumerate(((el, C_EL, 'Electricity', E_SUB, CHP_EL, '#27AE60', f'CHP {CHP_EL:.0f} kW{E_SUB}'), (co, C_CO, 'Cooling', TH_SUB, CHILLER_CO, '#7D3C98', f'Abs. chiller {CHILLER_CO:.1f} kW{TH_SUB}'), (th, C_TH, 'Heating', TH_SUB, CHP_TH, '#E67E22', f'CHP {CHP_TH:.0f} kW{TH_SUB}'))):
            unit = f'kW{sub}'
            daily = x.reshape(-1, 24).mean(axis=1)
            a = ax[0, col]
            a.plot(np.arange(1, 366), daily, color=colr, linewidth=0.9)
            a.axhline(cap, color=cap_c, linestyle='--', linewidth=1.2)
            note = f'{x.sum() / 1000:,.0f} MWh{sub}/yr\nmean {x.mean():.1f} kW{sub}'
            if name == 'Cooling':
                ce = d['Cooling:Electricity_kW'].sum() / 1000.0
                note = f'{x.sum() / 1000:,.0f} MWh{TH_SUB}/yr\n({ce:,.0f} MWh{E_SUB}, COP {x.sum() / 1000 / ce:.1f})\nmean {x.mean():.1f} kW{TH_SUB}'
            a.text(0.03, 0.96, note, transform=a.transAxes, va='top', fontsize=LEG_PT, bbox=dict(boxstyle='round,pad=0.3', facecolor='white', edgecolor='0.7'))
            a.set_xlabel('Day of the year', fontsize=LABEL_PT)
            a.set_ylabel(f'{name} ({unit})', fontsize=LABEL_PT)
            a.set_title(f'{name}: daily mean', fontsize=TITLE_PT)
            a.text(0.995, cap, cap_lab, transform=a.get_yaxis_transform(), ha='right', va='bottom', fontsize=LEG_PT, color=cap_c)
            a.tick_params(labelsize=TICK_PT)
            a.grid(True, alpha=0.3)
            lo, _ = a.get_ylim()
            note_frac = 0.065 * (1 + note.count('\n')) + 0.03
            a.set_ylim(lo, lo + (max(daily.max(), cap) - lo) / (1 - note_frac - 0.04))
            s = typical_week(x)
            w = x[s:s + 168]
            b = ax[1, col]
            b.fill_between(np.arange(168), w, color=colr, alpha=0.25)
            b.plot(np.arange(168), w, color=colr, linewidth=1.1)
            b.axhline(cap, color=cap_c, linestyle='--', linewidth=1.2)
            b.text(0.98, 0.97, f'- - {cap_lab}', transform=b.transAxes, ha='right', va='top', fontsize=LEG_PT, color=cap_c, bbox=dict(boxstyle='round,pad=0.2', facecolor='white', edgecolor='none'))
            for g in range(24, 168, 24):
                b.axvline(g, color='0.75', linestyle=':', linewidth=0.8)
            b.set_xticks(np.arange(12, 168, 24))
            b.set_xticklabels(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], fontsize=TICK_PT)
            b.set_xlim(0, 168)
            b.set_ylim(0, max(w.max(), cap) * 1.22)
            b.set_ylabel(f'{name} ({unit})', fontsize=LABEL_PT)
            b.set_title(f'Typical week (from day {s // 24 + 1})', fontsize=TITLE_PT)
            b.tick_params(axis='y', labelsize=TICK_PT)
            b.grid(True, axis='y', alpha=0.3)
        h = np.arange(8760) % 24
        a = ax[2, 0]
        x24 = np.arange(24)
        lab_el = f'Electricity (kW{E_SUB})'
        lab_co = f'Cooling (kW{TH_SUB})'
        lab_th = f'Heating (kW{TH_SUB})'
        a.bar(x24 - 0.27, pd.Series(el).groupby(h).mean(), 0.27, label=lab_el, color=C_EL)
        a.bar(x24, pd.Series(co).groupby(h).mean(), 0.27, label=lab_co, color=C_CO)
        a.bar(x24 + 0.27, pd.Series(th).groupby(h).mean(), 0.27, label=lab_th, color=C_TH)
        a.set_xticks(range(0, 24, 4))
        a.set_xlabel('Hour of the day', fontsize=LABEL_PT)
        a.set_ylabel('Average demand (kW)', fontsize=LABEL_PT)
        a.set_title('Average day', fontsize=TITLE_PT)
        a.set_ylim(0, max((pd.Series(v).groupby(h).mean().max() for v in (el, co, th))) * 1.1)
        a.tick_params(labelsize=TICK_PT)
        a.grid(True, axis='y', alpha=0.3)
        m = month_index()
        mo = ax[2, 1]
        xm = np.arange(12)
        em = [el[m == i].mean() for i in range(12)]
        cm = [co[m == i].mean() for i in range(12)]
        tm = [th[m == i].mean() for i in range(12)]
        mo.bar(xm - 0.27, em, 0.27, label=lab_el, color=C_EL)
        mo.bar(xm, cm, 0.27, label=lab_co, color=C_CO)
        mo.bar(xm + 0.27, tm, 0.27, label=lab_th, color=C_TH)
        mo.set_xticks(xm)
        mo.set_xticklabels([s_[0] for s_ in MONTHS], fontsize=TICK_PT)
        mo.set_xlabel('Month', fontsize=LABEL_PT)
        mo.set_ylabel('Average demand (kW)', fontsize=LABEL_PT)
        mo.set_title('Monthly mean', fontsize=TITLE_PT)
        mo.set_ylim(0, max(max(em), max(cm), max(tm)) * 1.1)
        mo.tick_params(axis='y', labelsize=TICK_PT)
        mo.grid(True, axis='y', alpha=0.3)
        b = ax[2, 2]
        names = [n for n, _ in SEASONS]
        e = [el[np.isin(m, ms)].mean() for _, ms in SEASONS]
        t_ = [th[np.isin(m, ms)].mean() for _, ms in SEASONS]
        c = [co[np.isin(m, ms)].mean() for _, ms in SEASONS]
        xs = np.arange(4)
        b.bar(xs - 0.27, e, 0.27, label=lab_el, color=C_EL)
        b.bar(xs, c, 0.27, label=lab_co, color=C_CO)
        b.bar(xs + 0.27, t_, 0.27, label=lab_th, color=C_TH)
        b.set_xticks(xs)
        b.set_xticklabels(names, fontsize=TICK_PT, rotation=30)
        b.set_ylim(0, max(max(e), max(c), max(t_)) * 1.1)
        b.set_xlabel('Season', fontsize=LABEL_PT)
        b.set_ylabel('Average demand (kW)', fontsize=LABEL_PT)
        b.set_title('Seasonal mean', fontsize=TITLE_PT)
        b.tick_params(axis='y', labelsize=TICK_PT)
        b.grid(True, axis='y', alpha=0.3)
        fig.legend(*a.get_legend_handles_labels(), loc='outside lower center', ncol=3, fontsize=LEG_PT + 0.5, frameon=False)
        p = os.path.join(OUT, 'step0_demand_patterns.png')
        plt.savefig(p, dpi=300, bbox_inches='tight')
        plt.close()
        return p

    def main():
        os.makedirs(OUT, exist_ok=True)
        d = load()
        el, th = (d['electric'].values, d['thermal'].values)
        print(f'\n  elektrik  ort {el.mean():6.1f} kW  tepe {el.max():6.1f}  yillik {el.sum() / 1000:7.1f} MWh')
        print(f'  isil      ort {th.mean():6.1f} kW  tepe {th.max():6.1f}  yillik {th.sum() / 1000:7.1f} MWh')
        co = d['cooling'].values
        print(f'  sogutma  ort {co.mean():6.1f} kW  tepe {co.max():6.1f}  yillik {co.sum() / 1000:7.1f} MWh')
        net = d['electric_net'].values
        print(f"  --- hizmet gorunumu (Sekil 4): chiller elektrigi {d['Cooling:Electricity_kW'].sum() / 1000:.1f} MWh sogutmaya ait")
        print(f'  elektrik(net) ort {net.mean():6.1f} kW  tepe {net.max():6.1f}  yillik {net.sum() / 1000:7.1f} MWh')
        print(f'  isi/guc {th.sum() / net.sum():.2f}   sogutma/guc {co.sum() / net.sum():.2f}')
        ce = d['Cooling:Electricity_kW'].values
        print(f'  elektrikli chiller olculen mevsimsel COP {co.sum() / ce.sum():.3f}\n')
        print('  elektrik uc kullanim paylari (yillik):')
        for c, lab, _ in EL_PARTS:
            print(f'    {lab:14s} %{100 * d[c].sum() / el.sum():5.1f}   {d[c].sum() / 1000:7.1f} MWh')
        print(f"    {'Other':14s} %{100 * d['other_el'].sum() / el.sum():5.1f}   {d['other_el'].sum() / 1000:7.1f} MWh")
        print('  isil uc kullanim paylari (yillik):')
        for c, lab, _ in TH_PARTS:
            print(f'    {lab:20s} %{100 * d[c].sum() / th.sum():5.1f}   {d[c].sum() / 1000:7.1f} MWh')
        print('\n  ' + breakdown(d))
        print('  ' + patterns(d))
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 1.5 Figure: methodology
# Draws the flowchart of the methodology.
# --------------------------------------------------------------------------------------------------
def methodology_flowchart(run=True):
    __file__ = str(ROOT / 'study/01_demand/analyze/methodology_flowchart.py')
    __name__ = '__main__' if run else 'methodology_flowchart'
    import os
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
    from matplotlib.path import Path as MPath
    HERE = os.path.dirname(os.path.abspath(__file__))
    OUT = os.path.join(os.path.dirname(HERE), 'output')
    FIG_W_IN = 6.5
    STEP_PT, TITLE_PT, DESC_PT = (10.0, 12.0, 11.0)
    plt.rcParams['font.family'] = 'serif'
    plt.rcParams['font.serif'] = ['Times New Roman', 'Nimbus Roman', 'DejaVu Serif']
    C_EDGE = '#1F2A6E'
    C_FILL = 'white'
    C_ARROW = '#5D6D7E'
    C_TEXT = 'black'
    STEPS = [('Study site and facility', 'Location, climate zone and DOE/PNNL reference large-hotel model fixed'), ('Meteorological record', 'Hourly weather for the site obtained from TMYx'), ('Demand profiles', 'Electrical, thermal and cooling demand simulated using EnergyPlus software'), ('Grid-only plant', 'CHP at part-load efficiency, absorption chiller through a hydraulic separator, electric chiller and boiler, grid electricity'), ('Blending scenarios', 'Hydrogen and residual electricity demand derived for 5, 10, 15 and 20 vol% H$_2$'), ('System selection', 'PV (0–350 kW), converter, electrolyser and tank selected in HOMER Pro: lowest NPC among systems with an array and a tank'), ('Economic and emissions analysis', 'OPEX, total NPC, LCOH and net operational CO$_2$ against two references; sensitivity analysis'), ('Results', 'Blending ratio and PV size compared on OPEX, NPC and net CO$_2$')]
    LEFT = 4
    BOX_W, GAP = (5.6, 0.2)
    COL_X = (0.45, 7.3)
    GUTTER_X = 6.6
    MARGIN = 0.06
    X0 = COL_X[0] - 0.23 - MARGIN
    X1 = COL_X[1] + BOX_W + MARGIN
    SPAN = X1 - X0
    UNIT_PT = 72 * FIG_W_IN / SPAN
    LINE_H = DESC_PT * 1.35 / UNIT_PT
    TITLE_H = TITLE_PT * 1.2 / UNIT_PT
    PAD_TOP, PAD_MID, PAD_BOT = (0.14, 0.11, 0.09)
    ROOM_PT = (BOX_W * 0.94 - 0.45) * UNIT_PT

    def text_drop(title):
        return PAD_TOP + TITLE_H * (1 + title.count('\n')) + PAD_MID

    def _text_pt(fig, s, size, weight):
        txt = fig.text(0, 0, s, fontsize=size, fontweight=weight)
        w = txt.get_window_extent(fig.canvas.get_renderer()).width
        txt.remove()
        return w * 72 / fig.dpi

    def wrap(fig, s, size, weight):
        lines, cur = ([], '')
        for word in s.split():
            trial = f'{cur} {word}' if cur else word
            if cur and _text_pt(fig, trial, size, weight) > ROOM_PT:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        if cur:
            lines.append(cur)
        return '\n'.join(lines)

    def wrapped_steps():
        scratch = plt.figure()
        scratch.canvas.draw()
        steps = [(wrap(scratch, title, TITLE_PT, 'bold'), wrap(scratch, desc, DESC_PT, 'normal')) for title, desc in STEPS]
        plt.close(scratch)
        return steps

    def box_height(title, desc):
        return text_drop(title) + LINE_H * (1 + desc.count('\n')) + PAD_BOT

    def row_heights(steps):
        n_right = len(steps) - LEFT
        rows = max(LEFT, n_right)
        out = []
        for r in range(rows):
            need = []
            if r < LEFT:
                need.append(box_height(*steps[r]))
            if r < n_right:
                need.append(box_height(*steps[LEFT + r]))
            out.append(max(need))
        return out

    def draw(ax, x, y, i, title, desc, box_h):
        ax.add_patch(FancyBboxPatch((x, y), BOX_W, box_h, boxstyle='round,pad=0.02,rounding_size=0.10', linewidth=1.2, edgecolor=C_EDGE, facecolor=C_FILL))
        ax.add_patch(plt.Circle((x, y + box_h / 2), 0.23, facecolor=C_EDGE, edgecolor='none', zorder=3))
        ax.text(x, y + box_h / 2, str(i), ha='center', va='center', color='white', fontsize=STEP_PT, fontweight='bold', zorder=4)
        ax.text(x + 0.45, y + box_h - 0.2, title, ha='left', va='top', fontsize=TITLE_PT, fontweight='bold', color=C_EDGE, gid='title')
        ax.text(x + 0.45, y + box_h - text_drop(title), desc, ha='left', va='top', fontsize=DESC_PT, color=C_TEXT, linespacing=1.35, gid='desc')

    def _width(fig, ax, txt):
        inv = ax.transData.inverted()
        bb = txt.get_window_extent(fig.canvas.get_renderer())
        return inv.transform((bb.x1, 0))[0] - inv.transform((bb.x0, 0))[0]

    def fit_text(fig, ax, limit_frac=0.94):
        fig.canvas.draw()
        room = BOX_W * limit_frac - 0.45
        titles = [x for x in ax.texts if x.get_gid() == 'title']
        for _ in range(20):
            if max((_width(fig, ax, x) for x in titles)) <= room:
                break
            for x in titles:
                x.set_fontsize(x.get_fontsize() - 0.25)
            fig.canvas.draw()
        descs = [x for x in ax.texts if x.get_gid() == 'desc']
        for _ in range(20):
            if max((_width(fig, ax, x) for x in descs)) <= room:
                break
            for x in descs:
                x.set_fontsize(x.get_fontsize() - 0.25)
            fig.canvas.draw()

    def main():
        steps = wrapped_steps()
        n_right = len(steps) - LEFT
        row_h = row_heights(steps)
        rows = len(row_h)
        height = sum(row_h) + (rows - 1) * GAP + 2 * MARGIN
        fig = plt.figure(figsize=(FIG_W_IN, FIG_W_IN * height / SPAN))
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(X0, X1)
        ax.set_ylim(0, height)
        ax.axis('off')
        row_top, y = ([], height - MARGIN)
        for h in row_h:
            row_top.append(y)
            y -= h + GAP

        def centring(count):
            spare = sum(row_h[count:]) + (rows - count) * GAP
            return spare / 2
        offset = (centring(LEFT), centring(n_right))
        pos = []
        for i in range(len(steps)):
            col = 0 if i < LEFT else 1
            row = i if i < LEFT else i - LEFT
            y = row_top[row] - row_h[row] - offset[col]
            pos.append((COL_X[col], y, row_h[row]))
            draw(ax, COL_X[col], y, i + 1, *steps[i], row_h[row])
        for i in range(len(steps) - 1):
            (x0, y0, h0), (x1, y1, h1) = (pos[i], pos[i + 1])
            if i + 1 == LEFT:
                ya, yb = (y0 + h0 / 2, y1 + h1 / 2)
                verts = [(x0 + BOX_W + 0.05, ya), (GUTTER_X, ya), (GUTTER_X, yb), (x1 - 0.3, yb)]
                ax.add_patch(FancyArrowPatch(path=MPath(verts, [MPath.MOVETO] + [MPath.LINETO] * 3), arrowstyle='-|>', mutation_scale=13, linewidth=1.3, color=C_ARROW, joinstyle='round'))
            else:
                ax.add_patch(FancyArrowPatch((x0 + BOX_W / 2, y0 - 0.03), (x0 + BOX_W / 2, y0 - GAP + 0.03), arrowstyle='-|>', mutation_scale=13, linewidth=1.3, color=C_ARROW))
        os.makedirs(OUT, exist_ok=True)
        p = os.path.join(OUT, 'step0_methodology.png')
        fit_text(fig, ax)
        sizes = {g: sorted({round(x.get_fontsize(), 1) for x in ax.texts if x.get_gid() == g}) for g in ('title', 'desc')}
        print(f"  sayfadaki punto -> baslik {sizes['title']}, aciklama {sizes['desc']}")
        plt.savefig(p, dpi=300)
        plt.close()
        print('Grafik:', p)
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 1.6 Figure: system diagram
# Draws the energy-flow diagram of the coupled system.
# --------------------------------------------------------------------------------------------------
def system_diagram(run=True):
    __file__ = str(ROOT / 'study/01_demand/analyze/system_diagram.py')
    __name__ = '__main__' if run else 'system_diagram'
    import os
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import FancyBboxPatch, Patch
    HERE = os.path.dirname(os.path.abspath(__file__))
    OUT = os.path.join(os.path.dirname(HERE), 'output')
    FIG_W_IN, FIG_H_IN = (6.5, 5.15)
    BOX_PT, LEGEND_PT, NOTE_PT = (9.0, 8.5, 8.0)
    plt.rcParams['font.family'] = 'serif'
    plt.rcParams['font.serif'] = ['Times New Roman', 'Nimbus Roman', 'DejaVu Serif']
    C_EDGE = '#1F2A6E'
    C_NEW = '#DCE6F5'
    C_OLD = 'white'
    C_ENDS = '#F1F1F1'
    FLOW = {'gas': ('#7A5230', '-'), 'h2': ('#008A17', (0, (4, 2))), 'el': ('#1B64BE', '-'), 'heat': ('#C8322F', '-'), 'cool': ('#00877A', (0, (1, 1.5)))}
    LW = 1.6
    BH = 0.5
    fig = plt.figure(figsize=(FIG_W_IN, FIG_H_IN))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, FIG_W_IN)
    ax.set_ylim(-0.65, 4.5)
    ax.axis('off')

    def box(x, y, text, fill, w=0.86, h=BH):
        ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle='round,pad=0,rounding_size=0.05', facecolor=fill, edgecolor=C_EDGE, linewidth=1.0, zorder=3))
        ax.text(x, y, text, ha='center', va='center', fontsize=BOX_PT, zorder=4, linespacing=1.05)

    def flow(kind, points, arrow='->'):
        c, ls = FLOW[kind]
        xs, ys = zip(*points)
        if len(points) > 2:
            ax.plot(xs[:-1], ys[:-1], color=c, linestyle=ls, linewidth=LW, solid_capstyle='butt', zorder=2)
        ax.annotate('', xy=points[-1], xytext=points[-2], arrowprops=dict(arrowstyle=arrow, color=c, linestyle=ls, linewidth=LW, shrinkA=0, shrinkB=0, mutation_scale=9), zorder=2)
    Y_FUEL, Y_ABS, Y_MID, Y_BUS, Y_LOW = (4.05, 3.15, 2.25, 1.35, 0.45)
    X_SRC, X_H2, X_CONV, X_BOIL, X_CHIL, X_DEM = (0.62, 1.95, 3.05, 3.92, 4.92, 5.98)
    box(X_SRC, Y_FUEL, 'Natural gas\nsupply', C_ENDS)
    box(X_SRC, Y_LOW, 'Electricity\ngrid', C_ENDS)
    box(X_DEM, Y_FUEL, 'Heating and\nhot water', C_ENDS)
    box(X_DEM, (Y_ABS + Y_MID) / 2, 'Cooling', C_ENDS, h=Y_ABS - Y_MID + BH)
    box(X_DEM, Y_BUS, 'Electrical\nload', C_ENDS)
    box(X_CONV, Y_FUEL, 'CHP unit\n160 kW$_{\\mathrm{e}}$', C_OLD, w=1.0)
    box(X_CHIL, Y_ABS, 'Absorption\nchiller', C_OLD)
    box(X_CHIL, Y_MID, 'Electric\nchiller', C_OLD)
    box(X_BOIL, Y_MID, 'Electric\nboiler', C_OLD)
    box(X_H2, Y_ABS, 'Hydrogen\ntank', C_NEW)
    box(X_H2, Y_MID, 'PEM\nelectrolyser', C_NEW)
    box(X_H2, Y_LOW, 'PV array', C_NEW)
    box(X_CONV, Y_LOW, 'Converter', C_NEW)
    ax.plot([0.25, X_DEM - 0.43], [Y_BUS, Y_BUS], color=FLOW['el'][0], linewidth=3.2, solid_capstyle='butt', zorder=1)
    ax.text(0.27, Y_BUS + 0.09, 'AC bus', fontsize=NOTE_PT, color=FLOW['el'][0], ha='left', va='bottom')
    flow('el', [(X_DEM - 0.6, Y_BUS), (X_DEM - 0.43, Y_BUS)])
    flow('gas', [(X_SRC + 0.43, Y_FUEL), (X_CONV - 0.5, Y_FUEL)])
    flow('h2', [(X_H2, Y_MID + BH / 2), (X_H2, Y_ABS - BH / 2)])
    flow('h2', [(X_H2, Y_ABS + BH / 2), (X_H2, Y_FUEL)])
    ax.plot([X_H2], [Y_FUEL], marker='o', markersize=4.5, color=FLOW['gas'][0], zorder=3)
    ax.text(X_H2, Y_FUEL + 0.1, 'blending', fontsize=NOTE_PT, ha='center', va='bottom')
    x_chp_el = X_CONV - 0.25
    flow('el', [(x_chp_el, Y_FUEL - BH / 2), (x_chp_el, Y_BUS)])
    flow('el', [(X_SRC, Y_LOW + BH / 2), (X_SRC, Y_BUS)], arrow='<->')
    flow('el', [(X_H2 + 0.43, Y_LOW), (X_CONV - 0.43, Y_LOW)])
    ax.text((X_H2 + X_CONV) / 2, Y_LOW + 0.07, 'DC', fontsize=NOTE_PT, color=FLOW['el'][0], ha='center', va='bottom')
    flow('el', [(X_CONV + 0.25, Y_LOW + BH / 2), (X_CONV + 0.25, Y_BUS)])
    flow('el', [(X_H2, Y_BUS), (X_H2, Y_MID - BH / 2)])
    flow('el', [(X_BOIL, Y_BUS), (X_BOIL, Y_MID - BH / 2)])
    flow('el', [(X_CHIL, Y_BUS), (X_CHIL, Y_MID - BH / 2)])
    flow('heat', [(X_CONV + 0.5, Y_FUEL), (X_DEM - 0.43, Y_FUEL)])
    flow('heat', [(X_CHIL, Y_FUEL), (X_CHIL, Y_ABS + BH / 2)])
    flow('heat', [(X_BOIL, Y_MID + BH / 2), (X_BOIL, Y_FUEL)])
    for x in (X_CHIL, X_BOIL):
        ax.plot([x], [Y_FUEL], marker='o', markersize=4.0, color=FLOW['heat'][0], zorder=3)
    y_sep = (Y_FUEL + Y_ABS + BH / 2) / 2
    ax.plot([X_CHIL], [y_sep], marker='s', markersize=6.5, markerfacecolor='white', markeredgecolor=FLOW['heat'][0], markeredgewidth=1.2, zorder=3)
    ax.text(X_CHIL - 0.1, y_sep, 'hydraulic\nseparator', fontsize=NOTE_PT, ha='right', va='center', linespacing=0.95)
    x_rej = (X_BOIL + X_CHIL) / 2
    flow('heat', [(x_rej, Y_FUEL), (x_rej, Y_FUEL + 0.34)])
    ax.plot([x_rej], [Y_FUEL], marker='o', markersize=4.0, color=FLOW['heat'][0], zorder=3)
    ax.text(x_rej + 0.07, Y_FUEL + 0.24, 'heat rejected', fontsize=NOTE_PT, ha='left', va='center')
    flow('cool', [(X_CHIL + 0.43, Y_ABS), (X_DEM - 0.43, Y_ABS)])
    flow('cool', [(X_CHIL + 0.43, Y_MID), (X_DEM - 0.43, Y_MID)])
    handles = [Line2D([], [], color=FLOW['gas'][0], linestyle=FLOW['gas'][1], linewidth=LW, label='Natural gas'), Line2D([], [], color=FLOW['h2'][0], linestyle=FLOW['h2'][1], linewidth=LW, label='Hydrogen'), Line2D([], [], color=FLOW['el'][0], linestyle=FLOW['el'][1], linewidth=LW, label='Electricity'), Line2D([], [], color=FLOW['heat'][0], linestyle=FLOW['heat'][1], linewidth=LW, label='Heat'), Line2D([], [], color=FLOW['cool'][0], linestyle=FLOW['cool'][1], linewidth=LW, label='Cooling'), Patch(facecolor=C_OLD, edgecolor=C_EDGE, label='Trigeneration plant'), Patch(facecolor=C_NEW, edgecolor=C_EDGE, label='Added equipment'), Patch(facecolor=C_ENDS, edgecolor=C_EDGE, label='Supply or demand')]
    ax.legend(handles=handles, loc='lower center', bbox_to_anchor=(0.5, 0.0), ncol=4, fontsize=LEGEND_PT, frameon=False, handlelength=2.4, columnspacing=1.4)
    os.makedirs(OUT, exist_ok=True)
    fig.savefig(os.path.join(OUT, 'step0_system_diagram.png'), dpi=300)
    print('ok')
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 2.1 Trigeneration plant
# Hourly model of the plant: part-load efficiency of the CHP engine, hydraulic coupling to the absorption chiller, electric boiler and electric chiller, and the least-cost load factor of the engine in every hour. Writes the hourly results and the plant figures.
# --------------------------------------------------------------------------------------------------
def plant_simulation(run=True):
    __file__ = str(ROOT / 'study/02_plant/analyze/plant_simulation.py')
    __name__ = '__main__' if run else 'plant_simulation'
    import os
    import sys
    import numpy as np
    import pandas as pd
    import matplotlib.pyplot as plt
    from datetime import datetime, timedelta
    import warnings
    warnings.filterwarnings('ignore')
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    plt.rcParams['figure.facecolor'] = 'white'
    plt.rcParams['axes.facecolor'] = 'white'
    plt.rcParams['axes.grid'] = True
    plt.rcParams['grid.alpha'] = 0.3
    plt.rcParams['font.size'] = 10
    BOILER_EFFICIENCY = 0.99
    ABS_COOL_KW = 70.3
    ABS_HEAT_IN_KW = 100.0
    COP_ABS = ABS_COOL_KW / ABS_HEAT_IN_KW
    RHO_CP_WATER = 4.08
    A_ENGINE = 7.4 / 3.6 * RHO_CP_WATER
    B_CHILLER = 4.8 * RHO_CP_WATER
    ABS_T_IN = np.array([70.0, 75.0, 80.0, 85.0, 90.0, 95.0])
    ABS_Q_IN = np.array([28.9, 46.7, 65.1, 87.2, 107.2, 125.0])
    ABS_Q_COOL = np.array([20.9, 36.9, 51.6, 64.1, 73.1, 78.4])

    def _abs_limit_one(q_chp):
        t_s = min(90.0, 70.0 + q_chp / A_ENGINE)
        k = 1.0 / A_ENGINE - 1.0 / B_CHILLER

        def q_curve(t_in):
            return 0.0 if t_in < ABS_T_IN[0] else float(np.interp(t_in, ABS_T_IN, ABS_Q_IN))
        lo, hi = (0.0, max(0.0, q_chp))
        for _ in range(60):
            q = 0.5 * (lo + hi)
            if q > q_curve(t_s - q * k):
                hi = q
            else:
                lo = q
        t_in = t_s - lo * k
        cool = 0.0 if t_in < ABS_T_IN[0] or lo <= 0 else float(np.interp(t_in, ABS_T_IN, ABS_Q_COOL))
        return (lo, cool)
    _Q_GRID = np.arange(0.0, 260.5, 0.5)
    _LIM = np.array([_abs_limit_one(q) for q in _Q_GRID])

    def abs_limit(q_chp):
        h = np.interp(q_chp, _Q_GRID, _LIM[:, 0])
        c = np.interp(q_chp, _Q_GRID, _LIM[:, 1])
        cop = np.divide(c, h, out=np.zeros_like(h, dtype=float), where=h > 0)
        return (h, c, cop)
    COP_ELEC_CHILLER = 3.13665
    LHV_NG_KWH_M3 = 9.5
    PRICE_NG_USD_M3 = round(20.162645 / 44.5107, 4)
    PRICE_IMPORT_USD_KWH = round(534.3089 / 100 / 44.5107, 4)
    PRICE_EXPORT_USD_KWH = 0.0
    COLORS = {'electricity': '#3498db', 'heat': '#e74c3c', 'chp_elec': '#2ecc71', 'chp_heat': '#f39c12', 'efficiency': '#9b59b6'}

    class DemandAnalysis:

        def __init__(self, output_dir='output'):
            self.output_dir = output_dir
            self.base_dir = os.getcwd()
            os.makedirs(output_dir, exist_ok=True)
            self.chp_params = {'manufacturer': '2G Energy', 'model': 'Agenitor 404 EG', 'fuel_type': 'natural_gas', 'electrical_capacity_kw': 160.0, 'thermal_capacity_kw': 172.0, 'fuel_input_kw': 395.0, 'electrical_efficiency': 0.405, 'thermal_efficiency': 0.435, 'total_efficiency': 0.84, 'min_load': 0.5, 'max_load': 1.0, 'part_load_data': {0.5: {'elec': 0.366, 'thermal': 0.447}, 0.75: {'elec': 0.386, 'thermal': 0.438}, 1.0: {'elec': 0.405, 'thermal': 0.435}}, 'startup_time_min': 5, 'h2_max_ratio': 0.2, 'maintenance_interval_h': 8000, 'expected_lifetime_h': 80000}
            self.simulation_days = 365
            self.hours_per_day = 24
            self.total_hours = self.simulation_days * self.hours_per_day
            self.demand_data = None
            self.chp_analysis = None

        def load_demand_data(self, csv_path):
            print(f'Talep verileri yukleniyor: {csv_path}')
            print('=' * 60)
            if not os.path.exists(csv_path):
                raise FileNotFoundError(f'CSV dosyasi bulunamadi: {csv_path}')
            df = pd.read_csv(csv_path)
            self.total_hours = len(df)
            heating = df['Heating:NaturalGas_kW'] * 0.8
            dhw = df['WaterSystems:NaturalGas_kW'] * 0.95
            start_date = datetime(2024, 1, 1, 0, 0, 0)
            self.demand_data = pd.DataFrame({'timestamp': [start_date + timedelta(hours=i) for i in range(self.total_hours)], 'hour': np.arange(self.total_hours) % 24, 'day_of_year': np.arange(self.total_hours) // 24 + 1, 'month': self._month_index(), 'electric_base_kw': df['Electricity:Facility_kW'] - df['Cooling:Electricity_kW'], 'heat_demand_kw': heating + dhw, 'cooling_demand_kw': df['Chillers:EnergyTransfer_kW'], 'outdoor_temp': self._epw_drybulb()})
            d = self.demand_data
            print(f'{self.total_hours} saatlik EnergyPlus verisi yuklendi')
            for name, col, unit in (('Elektrik (chiller haric)', 'electric_base_kw', 'kW_e'), ('Isitma', 'heat_demand_kw', 'kW_th'), ('Sogutma', 'cooling_demand_kw', 'kW_th')):
                v = d[col]
                print(f'   {name:<26} {v.sum() / 1000:7.1f} MWh   ort {v.mean():6.1f}  tepe {v.max():6.1f} {unit}')
            print(f'   Olculen elektrikli chiller COP: {COP_ELEC_CHILLER:.3f}')
            return self.demand_data

        @staticmethod
        def _month_index():
            days = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
            return np.repeat(np.arange(12), np.array(days) * 24)

        def _epw_drybulb(self):
            epw = os.path.join(self.base_dir, 'study', '01_demand', 'data', 'TUR_AL_Antalya.AP.173000_TMYx.2009-2023.epw')
            rows = open(epw, encoding='utf-8', errors='replace').read().splitlines()[8:]
            return np.array([float(r.split(',')[6]) for r in rows[:8760]])

        def _part_load_efficiency(self, lf):
            pl = self.chp_params['part_load_data']
            lo = np.where(lf <= 0.75, 0.5, 0.75)
            hi = np.where(lf <= 0.75, 0.75, 1.0)
            f = (lf - lo) / (hi - lo)
            e_lo = np.where(lf <= 0.75, pl[0.5]['elec'], pl[0.75]['elec'])
            e_hi = np.where(lf <= 0.75, pl[0.75]['elec'], pl[1.0]['elec'])
            t_lo = np.where(lf <= 0.75, pl[0.5]['thermal'], pl[0.75]['thermal'])
            t_hi = np.where(lf <= 0.75, pl[0.75]['thermal'], pl[1.0]['thermal'])
            return (e_lo + f * (e_hi - e_lo), t_lo + f * (t_hi - t_lo))

        def _hour_cost(self, lf):
            fuel, net = self._hour_flows(lf)
            return fuel / LHV_NG_KWH_M3 * PRICE_NG_USD_M3 + np.maximum(0.0, net) * PRICE_IMPORT_USD_KWH - np.maximum(0.0, -net) * PRICE_EXPORT_USD_KWH

        def _hour_flows(self, lf):
            d = self.demand_data
            heat, cool = (d['heat_demand_kw'].values, d['cooling_demand_kw'].values)
            el_base = d['electric_base_kw'].values
            cap = self.chp_params['electrical_capacity_kw']
            eta_el, eta_th = self._part_load_efficiency(np.full(len(heat), lf))
            p_el = cap * lf
            fuel = p_el / eta_el
            q = fuel * eta_th
            q_heat = np.minimum(heat, q)
            h_max, _, cop = abs_limit(q)
            need = np.divide(cool, cop, out=np.zeros_like(cool, dtype=float), where=cop > 0)
            q_abs = np.minimum(np.minimum(q - q_heat, need), h_max)
            p_dem = el_base + (cool - q_abs * cop) / COP_ELEC_CHILLER
            p_boiler = np.maximum(0.0, heat - q) / BOILER_EFFICIENCY
            net = p_dem + p_boiler - p_el
            return (fuel, net)

        def _least_cost_load_factor(self):
            lo_lim, hi_lim = (self.chp_params['min_load'], self.chp_params['max_load'])
            grid = np.linspace(lo_lim, hi_lim, 101)
            costs = np.vstack([self._hour_cost(lf) for lf in grid])
            best = grid[np.argmin(costs, axis=0)]
            best_cost = costs.min(axis=0)
            n = len(self.demand_data)
            lo, hi = (np.full(n, lo_lim), np.full(n, hi_lim))
            net_lo, net_hi = (self._hour_flows(lo)[1], self._hour_flows(hi)[1])
            for _ in range(50):
                mid = 0.5 * (lo + hi)
                pos = self._hour_flows(mid)[1] > 0
                lo = np.where(pos, mid, lo)
                hi = np.where(pos, hi, mid)
            match = np.where(net_lo <= 0, lo_lim, np.where(net_hi >= 0, hi_lim, 0.5 * (lo + hi)))
            match_cost = self._hour_cost(match)
            return np.where(match_cost <= best_cost, match, best)

        def analyze_chp_characteristics(self):
            print('\n' + '=' * 60)
            print('CHP KARAKTERISTIK ANALIZI (trijenerasyon)')
            print('=' * 60)
            chp = self.chp_params
            d = self.demand_data
            n = self.total_hours
            cap_elec = chp['electrical_capacity_kw']
            cap_heat = chp['thermal_capacity_kw']
            fuel_kw = chp['fuel_input_kw']
            print(f"\n   {chp['manufacturer']} {chp['model']}")
            print(f'   Elektrik {cap_elec:.0f} kW_e | Isi {cap_heat:.0f} kW_th | Yakit {fuel_kw:.0f} kW')
            print(f'   Absorpsiyonlu chiller {ABS_COOL_KW:.1f} kW_th sogutma / {ABS_HEAT_IN_KW:.0f} kW_th isi girisi, COP {COP_ABS:.3f}')
            heat_demand = d['heat_demand_kw'].values
            cool_demand = d['cooling_demand_kw'].values
            elec_base = d['electric_base_kw'].values
            load_factor = self._least_cost_load_factor()
            eta_el, eta_th = self._part_load_efficiency(load_factor)
            chp_elec_prod = cap_elec * load_factor
            chp_fuel_cons = chp_elec_prod / eta_el
            chp_heat_prod = chp_fuel_cons * eta_th
            q_rec_heat = np.minimum(heat_demand, chp_heat_prod)
            h_max, _, cop_abs = abs_limit(chp_heat_prod)
            need = np.divide(cool_demand, cop_abs, out=np.zeros_like(cool_demand, dtype=float), where=cop_abs > 0)
            q_abs = np.minimum(np.minimum(chp_heat_prod - q_rec_heat, need), h_max)
            cool_from_abs = q_abs * cop_abs
            cool_from_elec = cool_demand - cool_from_abs
            elec_chiller_kw = cool_from_elec / COP_ELEC_CHILLER
            elec_demand = elec_base + elec_chiller_kw
            heat_dumped = chp_heat_prod - q_rec_heat - q_abs
            heat_deficit = np.maximum(0.0, heat_demand - chp_heat_prod)
            boiler_elec = heat_deficit / BOILER_EFFICIENCY
            d['load_factor'] = load_factor
            d['chp_elec_prod'] = chp_elec_prod
            d['chp_heat_prod'] = chp_heat_prod
            d['chp_fuel_cons'] = chp_fuel_cons
            d['electricity_demand_kw'] = elec_demand
            d['q_rec_heat_kw'] = q_rec_heat
            d['q_abs_kw'] = q_abs
            d['cool_from_abs_kw'] = cool_from_abs
            d['cool_from_elec_kw'] = cool_from_elec
            d['elec_chiller_kw'] = elec_chiller_kw
            d['heat_dumped_kw'] = heat_dumped
            d['heat_deficit'] = heat_deficit
            d['boiler_elec_kw'] = boiler_elec
            d['elec_surplus'] = np.maximum(0.0, chp_elec_prod - elec_demand - boiler_elec)
            d['elec_deficit'] = np.maximum(0.0, elec_demand + boiler_elec - chp_elec_prod)
            d['heat_surplus'] = heat_dumped
            avail = np.maximum(0.0, chp_elec_prod - elec_demand)
            d['boiler_elec_cons'] = boiler_elec
            d['boiler_from_surplus'] = np.minimum(boiler_elec, avail)
            d['boiler_from_grid'] = boiler_elec - d['boiler_from_surplus']
            d['total_grid_import'] = d['elec_deficit']
            M = 1000.0
            print(f'\n   Yuk secimi (saatlik en dusuk maliyet)')
            print(f'      Ortalama yuk faktoru    {load_factor.mean() * 100:8.1f} %')
            print(f'      Tam yukte               {(load_factor >= 0.999).sum():8d} saat (%{100 * (load_factor >= 0.999).mean():.1f})')
            print(f'      Minimum yukte           {(load_factor <= 0.501).sum():8d} saat (%{100 * (load_factor <= 0.501).mean():.1f})')
            print(f'\n   Isi dagitimi (Denklem 5)')
            print(f'      Uretilen isi            {chp_heat_prod.sum() / M:8.1f} MWh_th')
            print(f'      Isitmaya giden          {q_rec_heat.sum() / M:8.1f} MWh_th')
            print(f"      Chiller'a giden         {q_abs.sum() / M:8.1f} MWh_th")
            print(f'      Atilan                  {heat_dumped.sum() / M:8.1f} MWh_th  (%{100 * heat_dumped.sum() / chp_heat_prod.sum():.2f})')
            print(f'      Kazan acigi             {heat_deficit.sum() / M:8.1f} MWh_th -> {boiler_elec.sum() / M:.1f} MWh_e')
            print(f'\n   Sogutma {cool_demand.sum() / M:.1f} MWh_th')
            print(f'      Absorpsiyonlu chiller   {cool_from_abs.sum() / M:8.1f} MWh_th  (%{100 * cool_from_abs.sum() / cool_demand.sum():.1f})')
            print(f'      Elektrikli chiller      {cool_from_elec.sum() / M:8.1f} MWh_th -> {elec_chiller_kw.sum() / M:.1f} MWh_e')
            print(f'\n   Elektrik')
            print(f'      Tesis talebi            {elec_demand.sum() / M:8.1f} MWh_e  (ort {elec_demand.mean():.1f} kW_e)')
            print(f'      CHP uretimi             {chp_elec_prod.sum() / M:8.1f} MWh_e')
            print(f"      Fazla / acik            {d['elec_surplus'].sum() / M:8.1f} / {d['elec_deficit'].sum() / M:.1f} MWh_e")
            print(f'      Yillik yakit            {chp_fuel_cons.sum() / M:8.1f} MWh')
            elec_coverage = np.where(elec_demand > 0, (chp_elec_prod / elec_demand * 100).clip(0, 100), 0)
            heat_coverage = np.where(heat_demand > 0, (q_rec_heat / heat_demand * 100).clip(0, 100), 0)
            load_factors = np.linspace(chp['min_load'], chp['max_load'], 100)
            electrical_efficiency = np.zeros_like(load_factors)
            thermal_efficiency = np.zeros_like(load_factors)
            part_load_data = chp['part_load_data']
            for idx, lf in enumerate(load_factors):
                if lf <= 0.75:
                    low, high = (0.5, 0.75)
                else:
                    low, high = (0.75, 1.0)
                f = (lf - low) / (high - low)
                electrical_efficiency[idx] = part_load_data[low]['elec'] + f * (part_load_data[high]['elec'] - part_load_data[low]['elec'])
                thermal_efficiency[idx] = part_load_data[low]['thermal'] + f * (part_load_data[high]['thermal'] - part_load_data[low]['thermal'])
            total_efficiency = electrical_efficiency + thermal_efficiency
            self.chp_analysis = {'load_factors': load_factors, 'electrical_efficiency': electrical_efficiency, 'thermal_efficiency': thermal_efficiency, 'total_efficiency': total_efficiency, 'elec_coverage': elec_coverage, 'heat_coverage': heat_coverage}
            return self.chp_analysis

        def plot_demand_profiles(self):
            print('\nTalep profili grafikleri oluşturuluyor...')
            fig, axes = plt.subplots(3, 2, figsize=(16, 12))
            fig.suptitle('Electrical and thermal demand profiles', fontsize=14, fontweight='bold')
            df = self.demand_data
            chp = self.chp_params
            ax1 = axes[0, 0]
            daily_elec = df.groupby('day_of_year')['electricity_demand_kw'].mean()
            daily_heat = df.groupby('day_of_year')['heat_demand_kw'].mean()
            ax1.plot(daily_elec.index, daily_elec.values, color=COLORS['electricity'], label='Electrical demand', linewidth=1.5)
            ax1.axhline(y=chp['electrical_capacity_kw'], color=COLORS['chp_elec'], linestyle='--', label=f"CHP capacity ({chp['electrical_capacity_kw']} kW)")
            ax1.set_xlabel('Day')
            ax1.set_ylabel('Electrical demand (kW)')
            ax1.set_title('Daily average electrical demand over the year')
            ax1.legend(loc='upper left', bbox_to_anchor=(0.28, 1))
            ax1.set_xlim(1, 365)
            total_elec_mwh = df['electricity_demand_kw'].sum() / 1000
            avg_elec_kw = df['electricity_demand_kw'].mean()
            ax1.text(0.03, 0.94, f'Total: {total_elec_mwh:,.0f} MWh/yr\nmean: {avg_elec_kw:.1f} kW', transform=ax1.transAxes, verticalalignment='top', bbox=dict(facecolor='white', alpha=0.9, edgecolor='gray', boxstyle='round,pad=0.5'))
            ax2 = axes[0, 1]
            ax2.plot(daily_heat.index, daily_heat.values, color=COLORS['heat'], label='Thermal demand', linewidth=1.5)
            ax2.axhline(y=chp['thermal_capacity_kw'], color=COLORS['chp_heat'], linestyle='--', label=f"CHP capacity ({chp['thermal_capacity_kw']} kW)")
            ax2.set_xlabel('Day')
            ax2.set_ylabel('Thermal demand (kW)')
            ax2.set_title('Daily average thermal demand over the year')
            ax2.legend(loc='upper left', bbox_to_anchor=(0.28, 1))
            ax2.set_xlim(1, 365)
            total_heat_mwh = df['heat_demand_kw'].sum() / 1000
            avg_heat_kw = df['heat_demand_kw'].mean()
            ax2.text(0.03, 0.94, f'Total: {total_heat_mwh:,.0f} MWh/yr\nmean: {avg_heat_kw:.1f} kW', transform=ax2.transAxes, verticalalignment='top', bbox=dict(facecolor='white', alpha=0.9, edgecolor='gray', boxstyle='round,pad=0.5'))
            ax2.set_xlim(1, 365)
            ax3 = axes[1, 0]
            week_data = df.iloc[:168]
            ax3.fill_between(range(168), week_data['electricity_demand_kw'], alpha=0.3, color=COLORS['electricity'])
            ax3.plot(week_data['electricity_demand_kw'], color=COLORS['electricity'], linewidth=1.5, label='Electricity')
            ax3.axhline(y=chp['electrical_capacity_kw'], color=COLORS['chp_elec'], linestyle='--', linewidth=2)
            ax3.set_xlabel('Hour')
            ax3.set_ylabel('Demand (kW)')
            ax3.set_title('Typical week: electrical demand')
            for day in range(1, 7):
                ax3.axvline(x=day * 24, color='gray', linestyle=':', alpha=0.5)
            ax3.set_xticks([12, 36, 60, 84, 108, 132, 156])
            ax3.set_xticklabels(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
            ax4 = axes[1, 1]
            ax4.fill_between(range(168), week_data['heat_demand_kw'], alpha=0.3, color=COLORS['heat'])
            ax4.plot(week_data['heat_demand_kw'], color=COLORS['heat'], linewidth=1.5, label='Heat')
            ax4.axhline(y=chp['thermal_capacity_kw'], color=COLORS['chp_heat'], linestyle='--', linewidth=2)
            ax4.set_xlabel('Hour')
            ax4.set_ylabel('Demand (kW)')
            ax4.set_title('Typical week: thermal demand')
            for day in range(1, 7):
                ax4.axvline(x=day * 24, color='gray', linestyle=':', alpha=0.5)
            ax4.set_xticks([12, 36, 60, 84, 108, 132, 156])
            ax4.set_xticklabels(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
            ax5 = axes[2, 0]
            hourly_elec = df.groupby('hour')['electricity_demand_kw'].mean()
            hourly_heat = df.groupby('hour')['heat_demand_kw'].mean()
            width = 0.35
            x = np.arange(24)
            bars1 = ax5.bar(x - width / 2, hourly_elec.values, width, color=COLORS['electricity'], alpha=0.8, label='Electricity')
            bars2 = ax5.bar(x + width / 2, hourly_heat.values, width, color=COLORS['heat'], alpha=0.8, label='Heat')
            ax5.set_xlabel('Hour')
            ax5.set_ylabel('Average demand (kW)')
            ax5.set_title('Average 24 h demand profile')
            ax5.set_xticks(range(0, 24, 2))
            ax5.legend()
            ax6 = axes[2, 1]
            seasons = {'Winter': [12, 1, 2], 'Spring': [3, 4, 5], 'Summer': [6, 7, 8], 'Autumn': [9, 10, 11]}
            season_data = []
            for season, months in seasons.items():
                season_elec = df[df['month'].isin(months)]['electricity_demand_kw'].mean()
                season_heat = df[df['month'].isin(months)]['heat_demand_kw'].mean()
                season_data.append([season, season_elec, season_heat])
            season_df = pd.DataFrame(season_data, columns=['Season', 'Electricity', 'Heat'])
            x = np.arange(4)
            width = 0.35
            bars1 = ax6.bar(x - width / 2, season_df['Electricity'], width, color=COLORS['electricity'], alpha=0.8, label='Electricity')
            bars2 = ax6.bar(x + width / 2, season_df['Heat'], width, color=COLORS['heat'], alpha=0.8, label='Heat')
            ax6.set_xlabel('Season')
            ax6.set_ylabel('Average demand (kW)')
            ax6.set_title('Seasonal demand comparison')
            ax6.set_xticks(x)
            ax6.set_xticklabels(season_df['Season'])
            ax6.legend()
            plt.tight_layout()
            plt.savefig(f'{self.output_dir}/step1_demand_profiles.png', dpi=300, bbox_inches='tight')
            plt.close()
            print(f'step1_demand_profiles.png kaydedildi')

        def plot_chp_characteristics(self):
            print('CHP karakteristik grafikleri oluşturuluyor...')
            fig = plt.figure(figsize=(14, 16))
            gs = fig.add_gridspec(3, 2, height_ratios=[1, 1, 0.6])
            fig.suptitle('CHP unit characteristics', fontsize=14, fontweight='bold')
            chp = self.chp_params
            analysis = self.chp_analysis
            ax1 = fig.add_subplot(gs[0, 0])
            load = analysis['load_factors'] * 100
            ax1.axvspan(0, 50, color='#e74c3c', alpha=0.1, label='Off / startup region')
            ax1.plot(load, analysis['electrical_efficiency'] * 100, color=COLORS['electricity'], linewidth=2, label='Electrical efficiency')
            ax1.plot(load, analysis['thermal_efficiency'] * 100, color=COLORS['heat'], linewidth=2, label='Thermal efficiency')
            ax1.plot(load, analysis['total_efficiency'] * 100, color=COLORS['efficiency'], linewidth=2.5, label='Total efficiency')
            ax1.set_xlabel('Load factor (%)')
            ax1.set_ylabel('Efficiency (%)')
            ax1.set_title('CHP efficiency curves')
            ax1.legend(loc='lower right')
            ax1.set_xlim(0, 100)
            ax1.set_ylim(0, 100)
            ax1.grid(True, alpha=0.3)
            ax2 = fig.add_subplot(gs[0, 1])
            load_factors = analysis['load_factors']
            elec_output = chp['electrical_capacity_kw'] * load_factors
            heat_output = chp['thermal_capacity_kw'] * load_factors
            ax2.axvspan(0, 50, color='#e74c3c', alpha=0.1, label='Off region')
            ax2.plot(load_factors * 100, elec_output, color=COLORS['electricity'], linewidth=2, label='Electrical output')
            ax2.plot(load_factors * 100, heat_output, color=COLORS['heat'], linewidth=2, label='Heat output')
            ax2.set_xlabel('Load factor (%)')
            ax2.set_ylabel('Power output (kW)')
            ax2.set_title('CHP power output')
            ax2.legend(loc='upper left')
            ax2.set_xlim(0, 100)
            ax2.grid(True, alpha=0.3)
            ax3 = fig.add_subplot(gs[1, 0])
            elec_coverage = analysis['elec_coverage']
            ax3.hist(elec_coverage, bins=25, alpha=0.7, color=COLORS['electricity'], edgecolor='black')
            ax3.axvline(x=elec_coverage.mean(), color='navy', linestyle='--', linewidth=2, label=f'Mean: %{elec_coverage.mean():.0f}')
            ax3.set_xlabel('Coverage (%)')
            ax3.set_ylabel('Frequency (h)')
            ax3.set_title('Electrical demand coverage')
            ax3.legend(loc='upper left')
            ax3.grid(True, alpha=0.3)
            ax5 = fig.add_subplot(gs[1, 1])
            heat_coverage = analysis['heat_coverage']
            ax5.hist(heat_coverage, bins=25, alpha=0.7, color=COLORS['heat'], edgecolor='black')
            ax5.axvline(x=heat_coverage.mean(), color='darkred', linestyle='--', linewidth=2, label=f'Mean: %{heat_coverage.mean():.0f}')
            ax5.set_xlabel('Coverage (%)')
            ax5.set_ylabel('Frequency (h)')
            ax5.set_title('Thermal demand coverage')
            ax5.legend(loc='upper left')
            ax5.grid(True, alpha=0.3)
            ax4 = fig.add_subplot(gs[2, :])
            ax4.axis('off')
            summary_text = f"\n╔══════════════════════════════════════════════════════════╗\n║                 CHP UNIT SUMMARY                        ║\n╠══════════════════════════════════════════════════════════╣\n║  Elektrik Kapasitesi:     {chp['electrical_capacity_kw']:>6} kW                    ║\n║  Thermal capacity:          {chp['thermal_capacity_kw']:>6} kW                    ║\n║  Electrical efficiency:    {chp['electrical_efficiency'] * 100:>6.0f} %                     ║\n║  Thermal efficiency:         {chp['thermal_efficiency'] * 100:>6.0f} %                     ║\n║  Toplam Verimlilik:       {chp['total_efficiency'] * 100:>6.0f} %                     ║\n║  Minimum load:             {chp['min_load'] * 100:>6.0f} %                     ║\n║  Maximum H2 fraction:       {chp['h2_max_ratio'] * 100:>6.0f} %                     ║\n╠══════════════════════════════════════════════════════════╣\n║             DEMAND COVERAGE STATISTICS               ║\n╠══════════════════════════════════════════════════════════╣\n║  Elektrik demand coverage (mean): {elec_coverage.mean():>5.1f} %                 ║\n║  Isı demand coverage (mean):      {heat_coverage.mean():>5.1f} %                 ║\n║  Elektrik demand coverage (min): {elec_coverage.min():>5.1f} %                 ║\n║  Isı demand coverage (min):      {heat_coverage.min():>5.1f} %                 ║\n╚══════════════════════════════════════════════════════════╝\n"
            ax4.text(0.5, 0.5, summary_text, transform=ax4.transAxes, fontsize=11, fontfamily='monospace', verticalalignment='center', horizontalalignment='center', bbox=dict(boxstyle='round', facecolor='lightgray', alpha=0.8))
            plt.tight_layout()
            plt.savefig(f'{self.output_dir}/step1_chp_characteristics.png', dpi=300, bbox_inches='tight')
            plt.close()
            print(f'step1_chp_characteristics.png kaydedildi (Final Layout)')

        def plot_combined_analysis(self):
            print('Birleşik analiz grafiği oluşturuluyor...')
            fig, axes = plt.subplots(2, 3, figsize=(18, 10))
            fig.suptitle('Cogeneration system: demand and CHP analysis', fontsize=16, fontweight='bold')
            df = self.demand_data
            chp = self.chp_params
            ax1 = axes[0, 0]
            daily = df.groupby('day_of_year')['electricity_demand_kw'].mean()
            ax1.fill_between(daily.index, daily.values, alpha=0.3, color=COLORS['electricity'])
            ax1.plot(daily.values, color=COLORS['electricity'], linewidth=1.5)
            ax1.axhline(y=chp['electrical_capacity_kw'], color='green', linestyle='--', linewidth=2)
            ax1.set_title('Annual electrical demand')
            ax1.set_ylabel('kW')
            ax1.set_xlabel('Day')
            ax2 = axes[0, 1]
            daily_heat = df.groupby('day_of_year')['heat_demand_kw'].mean()
            ax2.fill_between(daily_heat.index, daily_heat.values, alpha=0.3, color=COLORS['heat'])
            ax2.plot(daily_heat.values, color=COLORS['heat'], linewidth=1.5)
            ax2.axhline(y=chp['thermal_capacity_kw'], color='orange', linestyle='--', linewidth=2)
            ax2.set_title('Annual thermal demand')
            ax2.set_ylabel('kW')
            ax2.set_xlabel('Day')
            ax3 = axes[0, 2]
            scatter = ax3.scatter(df['outdoor_temp'], df['heat_demand_kw'], c=df['month'], cmap='coolwarm', alpha=0.3, s=5)
            ax3.set_xlabel('Ambient temperature (°C)')
            ax3.set_ylabel('Thermal demand (kW)')
            ax3.set_title('Ambient temperature versus thermal demand')
            plt.colorbar(scatter, ax=ax3, label='Ay')
            ax4 = axes[1, 0]
            hourly_elec = df.groupby('hour')['electricity_demand_kw'].mean()
            hourly_heat = df.groupby('hour')['heat_demand_kw'].mean()
            ax4.plot(hourly_elec.index, hourly_elec.values, color=COLORS['electricity'], linewidth=2, marker='o', label='Electricity')
            ax4.plot(hourly_heat.index, hourly_heat.values, color=COLORS['heat'], linewidth=2, marker='s', label='Heat')
            ax4.set_xlabel('Hour')
            ax4.set_ylabel('Average demand (kW)')
            ax4.set_title('Average 24 h profile')
            ax4.legend()
            ax4.set_xticks(range(0, 24, 3))
            ax5 = axes[1, 1]
            monthly_elec = df.groupby('month')['electricity_demand_kw'].mean()
            monthly_heat = df.groupby('month')['heat_demand_kw'].mean()
            x = np.arange(12)
            width = 0.35
            ax5.bar(x - width / 2, monthly_elec.values, width, color=COLORS['electricity'], label='Electricity')
            ax5.bar(x + width / 2, monthly_heat.values, width, color=COLORS['heat'], label='Heat')
            ax5.set_xlabel('Ay')
            ax5.set_ylabel('Average demand (kW)')
            ax5.set_title('Monthly demand comparison')
            ax5.set_xticks(x)
            ax5.set_xticklabels(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'])
            ax5.legend()
            ax6 = axes[1, 2]
            ax6.axis('off')
            metrics = f"\n┌────────────────────────────────────┐\n│     DEMAND SUMMARY                 │\n├────────────────────────────────────┤\n│ Elektrik Talebi                    │\n│   • Ortalama: {df['electricity_demand_kw'].mean():.0f} kW              │\n│   • Maksimum: {df['electricity_demand_kw'].max():.0f} kW             │\n│   • Annual: {df['electricity_demand_kw'].sum() / 1000:.0f} MWh           │\n├────────────────────────────────────┤\n│ Thermal demand                         │\n│   • Ortalama: {df['heat_demand_kw'].mean():.0f} kW              │\n│   • Maksimum: {df['heat_demand_kw'].max():.0f} kW             │\n│   • Annual: {df['heat_demand_kw'].sum() / 1000:.0f} MWh           │\n├────────────────────────────────────┤\n│ CHP ÜNİTESİ                     │\n│   • Elektrik: {chp['electrical_capacity_kw']} kW               │\n│   • Isı: {chp['thermal_capacity_kw']} kW                   │\n│   • Verimlilik: %{chp['total_efficiency'] * 100:.0f}              │\n│   • H2 Max: %{chp['h2_max_ratio'] * 100:.0f}                    │\n└────────────────────────────────────┘\n"
            ax6.text(0.1, 0.95, metrics, transform=ax6.transAxes, fontsize=11, fontfamily='monospace', verticalalignment='top', bbox=dict(boxstyle='round', facecolor='lightyellow', alpha=0.8))
            plt.tight_layout()
            plt.savefig(f'{self.output_dir}/step1_combined_analysis.png', dpi=300, bbox_inches='tight')
            plt.close()
            print(f'step1_combined_analysis.png kaydedildi')

        def plot_operating_regime(self):
            print('Isletme rejimi grafigi olusturuluyor...')
            import matplotlib.gridspec as gridspec
            d = self.demand_data
            cap_e = self.chp_params['electrical_capacity_kw']
            cap_th = self.chp_params['thermal_capacity_kw']
            lf = d['load_factor'].values
            p_el = d['chp_elec_prod'].values
            q_chp = d['chp_heat_prod'].values
            q_abs = d['q_abs_kw'].values
            cool = d['cool_from_abs_kw'].values
            month = d['month'].values
            MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
            C_EL, C_TH, C_ABS, C_COOL, C_REF = ('#e74c3c', '#d35400', '#16a085', '#16a085', '#7F8C8D')
            FIG_W = 7.0
            TITLE_PT, LABEL_PT, TICK_PT, LEG_PT = (9.0, 8.5, 7.5, 7.5)
            x = np.arange(12)

            def monthly(v):
                return [v[month == i].mean() for i in range(12)]
            fig = plt.figure(figsize=(FIG_W, 4.5))
            gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.12, 0.95], hspace=0.38, wspace=0.52, left=0.105, right=0.885, top=0.94, bottom=0.125)
            a = fig.add_subplot(gs[0, :])
            hours = np.arange(1, len(lf) + 1)
            for v, rating, colour, lab in ((p_el, cap_e, C_EL, 'CHP electrical output (%% of %.0f kW$_\\mathrm{e}$)' % cap_e), (q_chp, cap_th, C_TH, 'CHP heat output (%% of %.0f kW$_\\mathrm{th}$)' % cap_th), (q_abs, ABS_HEAT_IN_KW, C_ABS, 'Absorption chiller heat input (%% of %.0f kW$_\\mathrm{th}$)' % ABS_HEAT_IN_KW)):
                a.plot(hours, np.sort(v / rating * 100)[::-1], color=colour, linewidth=1.4, linestyle=(0, (5, 2)) if colour == C_TH else '-', label=lab)
            a.axhline(100, color=C_REF, linestyle='--', linewidth=1.0)
            a.text(len(lf) * 0.995, 101, 'rated', ha='right', va='bottom', fontsize=LEG_PT, color=C_REF)
            a.set_xlim(0, len(lf))
            a.set_ylim(0, 115)
            a.set_xlabel('Hours of the year, ranked', fontsize=LABEL_PT)
            a.set_ylabel('Share of rating (%)', fontsize=LABEL_PT)
            a.set_title('(a) Duration curves', fontsize=TITLE_PT, loc='left')
            a.legend(loc='lower left', fontsize=LEG_PT, framealpha=0.95)
            b = fig.add_subplot(gs[1, 0])
            b.bar(x, monthly(lf * 100), 0.68, color=C_EL)
            b.axhline(self.chp_params['min_load'] * 100, color=C_REF, linestyle='--', linewidth=1.0)
            b.set_ylim(0, 112)
            b.set_ylabel('Mean load ratio (%)', fontsize=LABEL_PT)
            b.set_title('(b) CHP unit', fontsize=TITLE_PT, loc='left')
            b2 = b.secondary_yaxis('right', functions=(lambda v: v / 100 * cap_e, lambda v: v / cap_e * 100))
            b2.set_ylabel('Electricity generated (kW$_\\mathrm{e}$)', fontsize=LABEL_PT)
            b2.tick_params(labelsize=TICK_PT)
            c = fig.add_subplot(gs[1, 1])
            c.bar(x, monthly(q_abs / ABS_HEAT_IN_KW * 100), 0.68, color=C_ABS)
            c.set_ylim(0, 112)
            c.set_ylabel('Mean load ratio (%)', fontsize=LABEL_PT)
            c.set_title('(c) Absorption chiller', fontsize=TITLE_PT, loc='left')
            c.text(0.97, 0.95, 'peak hour %.0f%% of rating' % (100 * q_abs.max() / ABS_HEAT_IN_KW), transform=c.transAxes, ha='right', va='top', fontsize=LEG_PT, color=C_ABS)
            c2 = c.secondary_yaxis('right', functions=(lambda v: v / 100 * ABS_COOL_KW, lambda v: v / ABS_COOL_KW * 100))
            c2.set_ylabel('Cooling delivered (kW$_\\mathrm{th}$)', fontsize=LABEL_PT)
            c2.tick_params(labelsize=TICK_PT)
            for ax in (b, c):
                ax.set_xticks(x)
                ax.set_xticklabels(MONTHS, fontsize=TICK_PT, rotation=45)
            for ax in (a, b, c):
                ax.tick_params(labelsize=TICK_PT)
                ax.grid(True, axis='y', alpha=0.3)
            plt.savefig(f'{self.output_dir}/step1_operating_regime.png', dpi=300)
            plt.close()
            print('step1_operating_regime.png kaydedildi')

        def plot_boiler_impact(self):
            print('Elektrikli Kazan analiz grafikleri oluşturuluyor...')
            df = self.demand_data.copy()
            fig, axes = plt.subplots(3, 1, figsize=(14, 18), sharex=False)
            fig.suptitle('Electric boiler analysis', fontsize=16, fontweight='bold')
            ax1 = axes[0]
            total_boiler_mwh = df['boiler_elec_cons'].sum() / 1000
            total_from_surplus_mwh = df['boiler_from_surplus'].sum() / 1000
            bar_width = 1.0
            ax1.bar(df.index, df['boiler_from_surplus'], width=bar_width, color='#2ecc71', alpha=1.0, label='CHP surplus')
            ax1.bar(df.index, df['boiler_from_grid'], bottom=df['boiler_from_surplus'], width=bar_width, color='#9b59b6', alpha=1.0, label='Grid import')
            ax1.set_ylabel('Power (kW)')
            ax1.set_title(f'Hourly electric boiler consumption (surplus + grid)')
            ax1.grid(True, alpha=0.3)
            import matplotlib.patches as mpatches
            legend_handles = [mpatches.Patch(color='none', label=f'Total boiler consumption {total_boiler_mwh:.3f} MWh'), mpatches.Patch(color='#9b59b6', label=f'Grid import {total_boiler_mwh - total_from_surplus_mwh:.3f} MWh'), mpatches.Patch(color='#2ecc71', label=f'Met by CHP surplus {total_from_surplus_mwh:.3f} MWh')]
            ax1.legend(handles=legend_handles, loc='upper left')
            ax2 = axes[1]
            total_base_deficit_mwh = df['elec_deficit'].sum() / 1000
            boiler_load_mwh = total_boiler_mwh - total_from_surplus_mwh
            bar_width = 1.0
            ax2.bar(df.index, df['elec_deficit'], width=bar_width, color='#e74c3c', alpha=1.0, label=f'Base electricity deficit {total_base_deficit_mwh:.3f} MWh')
            ax2.bar(df.index, df['boiler_from_grid'], bottom=df['elec_deficit'], width=bar_width, color='#9b59b6', alpha=1.0, label=f'Additional boiler load {boiler_load_mwh:.3f} MWh')
            total_grid_import_mwh = df['total_grid_import'].sum() / 1000
            ax2.plot([], [], ' ', label=f'Total grid import {total_grid_import_mwh:.3f} MWh')
            ax2.set_ylabel('Power (kW)')
            ax2.set_title('Total grid import including electric boiler load')
            ax2.grid(True, alpha=0.3)
            ax2.legend(loc='upper left')
            ax3 = axes[2]
            monthly_base = df.groupby('month')['elec_deficit'].sum() / 1000
            monthly_boiler_grid = df.groupby('month')['boiler_from_grid'].sum() / 1000
            monthly_total = monthly_base + monthly_boiler_grid
            months = np.array(range(1, 13))
            ax3.bar(months, monthly_base, label=f'Base electricity deficit {total_base_deficit_mwh:.1f} MWh', color='#e74c3c', alpha=1.0)
            ax3.bar(months, monthly_boiler_grid, bottom=monthly_base, label=f'Boiler grid load {total_boiler_mwh - total_from_surplus_mwh:.1f} MWh', color='#9b59b6', alpha=1.0)
            ax3.plot([], [], ' ', label=f'Total grid import {total_grid_import_mwh:.1f} MWh')
            for i, val in enumerate(monthly_total):
                if val > 0.1:
                    ax3.text(months[i], val + 0.2, f'{val:.1f}', ha='center', va='bottom', color='#c0392b', fontsize=9, fontweight='bold')
            ax3.set_xlabel('Ay')
            ax3.set_ylabel('Enerji (MWh)')
            ax3.set_title('Monthly grid import (base deficit + boiler load)')
            ax3.set_xticks(months)
            ax3.set_xticklabels(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'])
            ax3.legend(loc='upper left')
            ax3.grid(True, axis='y', alpha=0.3)
            print(f'   Kazan Toplam Tüketimi: {total_boiler_mwh:.4f} MWh')
            print(f'   CHP Fazlasından Karşılanan: {total_from_surplus_mwh:.4f} MWh')
            print(f'   Şebekeden Çekilen Kazan Yükü: {total_boiler_mwh - total_from_surplus_mwh:.4f} MWh')
            overlap_hours = df[df['boiler_from_surplus'] > 0.0001]
            if not overlap_hours.empty:
                print(f'   Çakışma Tespit Edildi ({len(overlap_hours)} saat):')
                for idx, row in overlap_hours.iterrows():
                    print(f"      - Satır {idx}: Elektrik Fazlası: {row['elec_surplus']:.2f} kW, Kazan Isı Açığı: {row['heat_deficit']:.2f} kW")
            else:
                print('   Not: Bu yük profilinde elektrik fazlası ile ısı açığı aynı saatlere denk gelmemektedir.')
            plt.tight_layout()
            plt.savefig(f'{self.output_dir}/step1_boiler_analysis.png', dpi=300, bbox_inches='tight')
            plt.close()
            print(f'step1_boiler_analysis.png kaydedildi')

        def plot_chp_load_profile(self):
            print('CHP yük profili grafiği oluşturuluyor...')
            df = self.demand_data.copy()
            fig, axes = plt.subplots(2, 1, figsize=(20, 10))
            fig.suptitle('CHP operating load profile (thermal load following)', fontsize=16, fontweight='bold')
            ax1 = axes[0]
            lf = df['load_factor'].values
            ax1.bar(df.index, lf * 100, width=1.0, color='#FF6B00', alpha=0.9)
            chp_on = np.sum(lf > 0)
            chp_off = len(lf) - chp_on
            avg_lf = lf[lf > 0].mean() * 100 if chp_on > 0 else 0
            lf_series = pd.Series(lf * 100)
            daily_avg = lf_series.rolling(window=24, center=True, min_periods=1).mean()
            ax1.plot(df.index, daily_avg, color='black', linewidth=1.2, alpha=0.85, label=f'Daily average (annual: %{avg_lf:.0f})')
            ax1.legend(loc='upper right', fontsize=9)
            ax1.set_ylabel('Load factor (%)')
            ax1.set_title(f'Hourly CHP load factor (running: {chp_on}h, off: {chp_off}h, Mean: %{avg_lf:.1f})')
            ax1.set_ylim(0, 110)
            ax1.grid(True, alpha=0.3)
            ax2 = axes[1]
            months = np.arange(1, 13)
            month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
            x = np.arange(12)
            monthly_avg_lf = np.array([df[df['month'] == m]['load_factor'].mean() * 100 for m in months])
            bar_colors = []
            for lf_val in monthly_avg_lf:
                if lf_val >= 90:
                    bar_colors.append('#27ae60')
                elif lf_val >= 70:
                    bar_colors.append('#f39c12')
                else:
                    bar_colors.append('#e74c3c')
            bars = ax2.bar(x, monthly_avg_lf, 0.6, color=bar_colors, alpha=0.9, zorder=2)
            avg_line = ax2.axhline(y=avg_lf, color='black', linestyle='--', linewidth=1.5, alpha=0.8, zorder=3, label=f'Annual average (%{avg_lf:.0f})')
            for bar, val in zip(bars, monthly_avg_lf):
                offset = 6.0 if abs(val - avg_lf) < 5 else 2.5
                ax2.text(bar.get_x() + bar.get_width() / 2, val + offset, f'%{val:.0f}', ha='center', va='bottom', fontsize=9, fontweight='bold', zorder=4)
            ax2_twin = ax2.twinx()
            monthly_heat_demand = np.array([df[df['month'] == m]['heat_demand_kw'].sum() / 1000 for m in months])
            monthly_chp_heat = np.array([df[df['month'] == m]['chp_heat_prod'].sum() / 1000 for m in months])
            line1, = ax2_twin.plot(x, monthly_heat_demand, 's-', color='#c0392b', linewidth=2, markersize=5, label='Thermal demand (MWh)')
            line2, = ax2_twin.plot(x, monthly_chp_heat, 'o-', color='#2980b9', linewidth=2, markersize=5, label='CHP heat (MWh)')
            ax2_twin.set_ylabel('Monthly energy (MWh)')
            from matplotlib.patches import Patch
            legend_elements = [Patch(facecolor='#27ae60', alpha=0.9, label='High load (>=90%)'), Patch(facecolor='#f39c12', alpha=0.9, label='Medium load (>=70%)'), Patch(facecolor='#e74c3c', alpha=0.9, label='Low load (<70%)'), avg_line, line1, line2]
            ax2.set_xticks(x)
            ax2.set_xticklabels(month_names)
            ax2.set_ylabel('Average load factor (%)')
            ax2.set_ylim(0, 110)
            ax2.set_title('Monthly average load factor and heat balance')
            ax2.legend(handles=legend_elements, loc='upper left', fontsize=8, ncol=2)
            ax2.grid(True, alpha=0.3, zorder=0)
            plt.tight_layout()
            plt.savefig(f'{self.output_dir}/step1_chp_load_profile.png', dpi=300, bbox_inches='tight')
            plt.close()
            print(f'step1_chp_load_profile.png kaydedildi')

        def export_data(self):
            print('\nVeriler birleştirilip data klasörüne aktarılıyor...')
            data_dir = os.path.join(self.base_dir, 'study', '02_plant', 'data')
            os.makedirs(data_dir, exist_ok=True)
            df = self.demand_data.copy()
            export_df = df[['electricity_demand_kw', 'heat_demand_kw', 'load_factor', 'chp_fuel_cons', 'chp_elec_prod', 'chp_heat_prod', 'elec_deficit', 'heat_deficit', 'elec_surplus', 'boiler_elec_cons', 'boiler_from_surplus', 'boiler_from_grid', 'total_grid_import', 'cooling_demand_kw', 'electric_base_kw', 'q_rec_heat_kw', 'q_abs_kw', 'cool_from_abs_kw', 'elec_chiller_kw', 'heat_dumped_kw']].copy()
            export_df.columns = ['Elec_Demand_kW', 'Heat_Demand_kW', 'CHP_Load_Factor', 'CHP_Fuel_kW', 'CHP_Elec_Gen_kW', 'CHP_Heat_Gen_kW', 'Base_Elec_Deficit_kW', 'Base_Heat_Deficit_kW', 'Base_Elec_Surplus_kW', 'Boiler_Total_Load_kW', 'Boiler_From_Surplus_kW', 'Boiler_From_Grid_kW', 'Total_Grid_Import_kW', 'Cooling_Demand_kW', 'Elec_Base_kW', 'CHP_Heat_To_Heating_kW', 'CHP_Heat_To_Chiller_kW', 'Abs_Chiller_Cooling_kW', 'Elec_Chiller_kW', 'Heat_Dumped_kW']
            output_file = os.path.join(data_dir, 'step1_simulation_results.csv')
            export_df.to_csv(output_file, index=True)
            print(f'step1_simulation_results.csv kaydedildi ({output_file})')
            print('ℹ Tüm veriler (Talep, CHP, Kazan, Şebeke) tek dosyada birleştirildi.')
            return True

        def run_step1(self):
            print('\n' + '=' * 70)
            print('ADIM 1: TALEP ANALİZİ BAŞLATILIYOR')
            print('=' * 70)
            csv_path = os.path.join(self.base_dir, 'study', '01_demand', 'data', 'antalya_large_hotel_8760h_STD2022.csv')
            if not os.path.exists(csv_path):
                print(f'HATA: Talep verisi bulunamadi: {csv_path}')
                print('   Once step0_simulate_hotel.py calistirilmali.')
                return False
            self.load_demand_data(csv_path)
            self.analyze_chp_characteristics()
            self.plot_demand_profiles()
            self.plot_chp_characteristics()
            self.plot_combined_analysis()
            self.plot_operating_regime()
            self.plot_boiler_impact()
            self.plot_chp_load_profile()
            self.export_data()
            print('\n' + '=' * 70)
            print('ADIM 1 TAMAMLANDI!')
            print('=' * 70)
            print(f'\nÇıktılar: {self.output_dir}/')
            print('   • step1_demand_profiles.png')
            print('   • step1_chp_characteristics.png')
            print('   • step1_combined_analysis.png')
            print('   • step1_boiler_analysis.png')
            print('   • step1_chp_load_profile.png (YENİ)')
            print('   • data/step1_simulation_results.csv')
            return True

    def main():
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        output_dir = os.path.join(base_dir, 'output')
        analysis = DemandAnalysis(output_dir=output_dir)
        analysis.run_step1()
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 2.2 Layout of the hourly figures
# One panel per service with the hourly series of the year and the monthly totals in an inset.
# --------------------------------------------------------------------------------------------------
def figure_layout(run=True):
    __file__ = str(ROOT / 'study/02_plant/analyze/figure_layout.py')
    __name__ = '__main__' if run else 'figure_layout'
    import matplotlib.pyplot as plt
    import numpy as np
    FIG_W_IN = 7.0
    TITLE_PT, LABEL_PT, TICK_PT, NOTE_PT, VALUE_PT = (9.0, 8.5, 7.5, 7.5, 6.0)
    INSET_TICK_PT, INSET_LABEL_PT = (6.5, 7.0)
    MONTH_LAB = ['J', 'F', 'M', 'A', 'M', 'J', 'J', 'A', 'S', 'O', 'N', 'D']
    DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    HEADROOM = 2.05
    INSET_BOX = [0.585, 0.585, 0.405, 0.385]

    def monthly_inset(ax, values, colour, dark, ylabel, fmt='{:.1f}'):
        b = ax.inset_axes(INSET_BOX)
        x = np.arange(12)
        b.bar(x, values, 0.7, color=colour, alpha=0.85)
        top = max(values.max(), 1e-06)
        for i, v in enumerate(values):
            if v >= 0.05:
                b.annotate(fmt.format(v), xy=(i, v), xytext=(0, 1.5), textcoords='offset points', ha='center', va='bottom', rotation=90, fontsize=VALUE_PT, color=dark)
        b.set_xticks(x)
        b.set_xticklabels(MONTH_LAB, fontsize=INSET_TICK_PT)
        b.set_xlim(-0.6, 11.6)
        b.set_ylim(0, top * 1.55)
        b.tick_params(axis='both', labelsize=INSET_TICK_PT, length=2, pad=1.5)
        b.set_ylabel(ylabel, fontsize=INSET_LABEL_PT, labelpad=2)
        b.grid(True, axis='y', alpha=0.3)
        b.set_axisbelow(True)
        b.set_facecolor('white')
        return b

    def draw(n_hours, series, out):
        month = np.repeat(np.arange(12), np.array(DAYS) * 24)
        starts = np.concatenate([[0], np.cumsum(DAYS)[:-1]]) * 24
        fig, axes = plt.subplots(len(series), 1, figsize=(FIG_W_IN, 2.55 * len(series)), constrained_layout=True, squeeze=False)
        for a, s in zip(axes[:, 0], series):
            res = s['res']
            a.fill_between(np.arange(n_hours), 0, res, step='mid', color=s['colour'], linewidth=0.0)
            a.plot(np.arange(n_hours), res, color=s['colour'], linewidth=0.35)
            a.set_xlim(0, n_hours)
            a.set_ylim(0, max(res.max(), 1.0) * HEADROOM)
            a.set_xticks(starts)
            a.set_xticklabels(MONTH_LAB, fontsize=TICK_PT, ha='left')
            a.tick_params(axis='y', labelsize=TICK_PT)
            a.set_ylabel(f"{s['ylab']} (kW{s['sub']})", fontsize=LABEL_PT)
            a.set_title(s['title'], fontsize=TITLE_PT, loc='left')
            a.text(0.012, 0.965, s['note'], transform=a.transAxes, va='top', ha='left', fontsize=NOTE_PT, bbox=dict(boxstyle='round,pad=0.3', facecolor='white', edgecolor='0.7'))
            a.grid(True, alpha=0.3)
            m = np.array([res[month == i].sum() / 1000 for i in range(12)])
            monthly_inset(a, m, s['colour'], s['dark'], f"Monthly (MWh{s['sub']})")
        plt.savefig(out, dpi=300, bbox_inches='tight')
        plt.close()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 2.3 Figure: energy supplied by the plant
# Plots the electricity, heat and cooling supplied by the trigeneration plant.
# --------------------------------------------------------------------------------------------------
def supplied_figure(run=True):
    __file__ = str(ROOT / 'study/02_plant/analyze/supplied_figure.py')
    __name__ = '__main__' if run else 'supplied_figure'
    import os
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    import numpy as np
    import pandas as pd
    draw = figure_layout(run=False).draw
    HERE = os.path.dirname(os.path.abspath(__file__))
    STEP1 = os.path.dirname(HERE)
    CSV = os.path.join(STEP1, 'data', 'step1_simulation_results.csv')
    OUT = os.path.join(STEP1, 'output', 'step1_supplied_by_chp.png')
    COP_ABS = 70.3 / 100.0
    BOILER_EFFICIENCY = 0.99
    COP_ELEC_CHILLER = 3.13665
    MONTH_LAB = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    C_EL, C_TH, C_CO = ('#e74c3c', '#d35400', '#16a085')
    C_EL_D, C_TH_D, C_CO_D = ('#c0392b', '#d35400', '#117a65')
    E_SUB, TH_SUB = ('$_\\mathrm{e}$', '$_\\mathrm{th}$')

    def load():
        d = pd.read_csv(CSV)
        M = 1000.0
        gen = d['CHP_Elec_Gen_kW'].values
        q_heat = d['CHP_Heat_To_Heating_kW'].values
        cool = d['Abs_Chiller_Cooling_kW'].values
        q_abs = d['CHP_Heat_To_Chiller_kW'].values
        e_load = (d['Elec_Demand_kW'] + d['Boiler_Total_Load_kW']).values
        base = d['Elec_Base_kW'].values
        to_base = np.minimum(base, gen).sum() / M
        exported = d['Base_Elec_Surplus_kW'].sum() / M
        to_mk = np.maximum(0.0, gen - base).sum() / M - exported
        return (d, [dict(name='electricity', sub=E_SUB, colour=C_EL, dark=C_EL_D, res=gen, served=np.maximum(0.0, e_load - gen), ylab='Electricity generated by CHP', label='Electricity', by='the CHP unit', eq=None, dem=base.sum() / M, dem_lab='electricity demand'), dict(name='heat', sub=TH_SUB, colour=C_TH, dark=C_TH_D, res=q_heat, served=d['Heat_Demand_kW'].values - q_heat, ylab='Heat recovered for heating', label='Heat', by='recovered engine heat', eq=None, dem=d['Heat_Demand_kW'].sum() / M, dem_lab='heating demand'), dict(name='cooling', sub=TH_SUB, colour=C_CO, dark=C_CO_D, res=cool, served=d['Cooling_Demand_kW'].values - cool, ylab='Cooling from absorption chiller', label='Cooling', by='the absorption chiller', eq=None, dem=d['Cooling_Demand_kW'].sum() / M, dem_lab='cooling demand')])

    def main():
        d, series = load()
        titles = {'electricity': '(a) Electricity supplied by the CHP unit', 'heat': '(b) Heat supplied by recovered engine heat', 'cooling': '(c) Cooling supplied by the absorption chiller'}
        ylabs = {'electricity': 'Electricity', 'heat': 'Heat', 'cooling': 'Cooling'}
        for s in series:
            tot = s['res'].sum() / 1000
            s['title'] = titles[s['name']]
            s['ylab'] = ylabs[s['name']]
            s['note'] = f"{tot:,.1f} MWh{s['sub']}/yr, {100 * tot / s['dem']:.1f}% of the {s['dem_lab']}"
        draw(len(d), series, OUT)
        print(f'  {OUT}')
        for s in series:
            tot_s, tot_r = (s['served'].sum() / 1000, s['res'].sum() / 1000)
            print(f"  {s['name']:<12} supplied {tot_r:8.1f}  not supplied {tot_s:7.1f} ({100 * tot_r / (tot_s + tot_r):5.1f}%)  peak {s['res'].max():7.1f} kW  hours {(s['res'] > 1e-06).sum():5d}")
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 2.4 Figure: load left to the grid
# Plots the electricity, heat and cooling that the CHP unit does not supply.
# --------------------------------------------------------------------------------------------------
def unmet_figure(run=True):
    __file__ = str(ROOT / 'study/02_plant/analyze/unmet_figure.py')
    __name__ = '__main__' if run else 'unmet_figure'
    import os
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    import numpy as np
    import pandas as pd
    draw = figure_layout(run=False).draw
    HERE = os.path.dirname(os.path.abspath(__file__))
    STEP1 = os.path.dirname(HERE)
    CSV = os.path.join(STEP1, 'data', 'step1_simulation_results.csv')
    OUT = os.path.join(STEP1, 'output', 'step1_unmet_by_chp.png')
    BOILER_EFFICIENCY = 0.99
    COP_ELEC_CHILLER = 3.13665
    MONTH_LAB = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    C_EL, C_TH, C_CO = ('#e74c3c', '#d35400', '#16a085')
    C_EL_D, C_TH_D, C_CO_D = ('#c0392b', '#d35400', '#117a65')
    E_SUB, TH_SUB = ('$_\\mathrm{e}$', '$_\\mathrm{th}$')

    def load():
        d = pd.read_csv(CSV)
        M = 1000.0
        base = d['Elec_Base_kW'].values
        chp = d['CHP_Elec_Gen_kW'].values
        ec = d['Elec_Chiller_kW'].values
        boil = d['Boiler_Total_Load_kW'].values
        left = np.maximum(0.0, chp - base)
        tot_mk = ec + boil
        covered = np.divide(np.minimum(left, tot_mk), tot_mk, out=np.zeros_like(tot_mk), where=tot_mk > 0)
        ec_grid, boil_grid = (ec * (1 - covered), boil * (1 - covered))
        e_boiler, e_chiller = (boil_grid.sum() / M, ec_grid.sum() / M)
        return (d, [dict(name='electricity', sub=E_SUB, colour=C_EL, dark=C_EL_D, res=np.maximum(0.0, base - chp), served=np.minimum(base, chp), ylab='Electricity not covered by the CHP unit', label='Electricity', by='grid import (cooling service excluded)', eq=None), dict(name='heat', sub=TH_SUB, colour=C_TH, dark=C_TH_D, res=BOILER_EFFICIENCY * boil_grid, served=d['Heat_Demand_kW'].values - BOILER_EFFICIENCY * boil_grid, ylab='Heat not covered by the CHP unit', label='Heat', by='electric boiler on grid power', eq=e_boiler), dict(name='cooling', sub=TH_SUB, colour=C_CO, dark=C_CO_D, res=COP_ELEC_CHILLER * ec_grid, served=d['Cooling_Demand_kW'].values - COP_ELEC_CHILLER * ec_grid, ylab='Cooling not covered by the CHP unit', label='Cooling', by='electric chiller on grid power', eq=e_chiller)])

    def main():
        d, series = load()
        titles = {'electricity': '(a) Electricity not covered by the CHP unit: grid import', 'heat': '(b) Heat not covered by the CHP unit: electric boiler on grid power', 'cooling': '(c) Cooling not covered by the CHP unit: electric chiller on grid power'}
        ylabs = {'electricity': 'Electricity', 'heat': 'Heat', 'cooling': 'Cooling'}
        for s in series:
            tot = s['res'].sum() / 1000
            share = 100 * tot / (tot + s['served'].sum() / 1000)
            eq = '' if s['eq'] is None else f" = {s['eq']:,.1f} MWh{E_SUB}"
            s['title'] = titles[s['name']]
            s['ylab'] = ylabs[s['name']]
            s['note'] = f"{tot:,.1f} MWh{s['sub']}/yr{eq}, {share:.1f}% of the {s['name']} demand"
            if s['name'] == 'electricity':
                s['note'] += '\n(cooling service excluded)'
        draw(len(d), series, OUT)
        print(f'  {OUT}')
        for s in series:
            tot_s, tot_r = (s['served'].sum() / 1000, s['res'].sum() / 1000)
            print(f"  {s['name']:<12} on site {tot_s:8.1f}  unmet by CHP {tot_r:7.1f} ({100 * tot_r / (tot_s + tot_r):5.1f}%)  peak {s['res'].max():7.1f} kW  hours {(s['res'] > 1e-06).sum():5d}")
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 3.1 Natural gas and hydrogen by blending ratio
# Splits the hourly fuel input of the engine between natural gas and hydrogen for blending ratios of 0, 5, 10, 15 and 20 vol% and writes the hourly and annual quantities.
# --------------------------------------------------------------------------------------------------
def fuel_split(run=True):
    __file__ = str(ROOT / 'study/03_fuel/analyze/fuel_split.py')
    __name__ = '__main__' if run else 'fuel_split'
    import pandas as pd
    import numpy as np
    import os
    LHV_NG_KWH_M3 = 9.5
    LHV_H2_KWH_M3 = 3.0
    LHV_H2_KWH_KG = 33.33
    DENSITY_H2_KG_M3 = LHV_H2_KWH_M3 / LHV_H2_KWH_KG
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    DATA_DIR = os.path.join(BASE_DIR, 'data')
    OUTPUT_DIR = os.path.join(BASE_DIR, 'output')
    STEP1_DATA_FILE = os.path.join(BASE_DIR, '..', '02_plant', 'data', 'step1_simulation_results.csv')
    PARAMETRIC_RESULTS_FILE = os.path.join(DATA_DIR, 'step2_parametric_results.csv')
    SUMMARY_REPORT_FILE = os.path.join(DATA_DIR, 'step2_summary_report.csv')

    def setup_directories():
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        print(f'Çalışma Dizini: {BASE_DIR}')
        print(f'Veri Dizini: {DATA_DIR}')
        print(f'Çıktı Dizini: {OUTPUT_DIR}')

    def calculate_energy_fraction(h2_vol_fraction):
        vol_ng = 1 - h2_vol_fraction
        energy_h2 = h2_vol_fraction * LHV_H2_KWH_M3
        energy_ng = vol_ng * LHV_NG_KWH_M3
        total_vol_energy = energy_h2 + energy_ng
        return energy_h2 / total_vol_energy

    def run_scenario(df, h2_vol_percent):
        h2_vol_frac = h2_vol_percent / 100.0
        h2_energy_frac = calculate_energy_fraction(h2_vol_frac)
        results = pd.DataFrame()
        results['Hour'] = df.index
        results['Total_Fuel_Input_kWh'] = df['CHP_Fuel_kW']
        results['H2_Energy_Input_kWh'] = results['Total_Fuel_Input_kWh'] * h2_energy_frac
        results['NG_Energy_Input_kWh'] = results['Total_Fuel_Input_kWh'] * (1 - h2_energy_frac)
        results['NG_Consumption_m3'] = results['NG_Energy_Input_kWh'] / LHV_NG_KWH_M3
        results['H2_Consumption_m3'] = results['H2_Energy_Input_kWh'] / LHV_H2_KWH_M3
        results['H2_Consumption_kg'] = results['H2_Energy_Input_kWh'] / LHV_H2_KWH_KG
        results['Grid_Import_kW'] = df['Total_Grid_Import_kW']
        results['Grid_Export_kW'] = df['Base_Elec_Surplus_kW']
        results['Scenario_H2_Vol'] = h2_vol_percent
        return results

    def main():
        if not os.path.exists(OUTPUT_DIR):
            setup_directories()
        print(f'Veri okunuyor: {STEP1_DATA_FILE}')
        try:
            base_df = pd.read_csv(STEP1_DATA_FILE)
        except FileNotFoundError:
            print(f'HATA: Girdi dosyası bulunamadı: {STEP1_DATA_FILE}')
            return
        scenarios = [0, 5, 10, 15, 20]
        all_results = []
        summary_data = []
        print('-' * 60)
        print(f"{'Senaryo (H2 Vol %)':<20} | {'Enerji Payı (H2 %)':<20}")
        print('-' * 60)
        for vol_pct in scenarios:
            res = run_scenario(base_df, vol_pct)
            all_results.append(res)
            total_h2_kg = res['H2_Consumption_kg'].sum()
            total_ng_m3 = res['NG_Consumption_m3'].sum()
            e_share = calculate_energy_fraction(vol_pct / 100.0) * 100
            print(f'%{vol_pct:<19} | %{e_share:<19.2f}')
            summary_data.append({'H2_Vol_Percent': vol_pct, 'H2_Energy_Percent': e_share, 'Total_H2_Consumption_kg': total_h2_kg, 'Total_NG_Consumption_m3': total_ng_m3})
        final_df = pd.concat(all_results, ignore_index=True)
        output_path = PARAMETRIC_RESULTS_FILE
        final_df.to_csv(output_path, index=False)
        print(f'\nDetaylı sonuçlar kaydedildi: {output_path}')
        summary_df = pd.DataFrame(summary_data)
        summary_path = SUMMARY_REPORT_FILE
        summary_df.to_csv(summary_path, index=False)
        print(f'Özet rapor kaydedildi: {summary_path}')
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 3.2 Figures: fuel consumption
# Plots the monthly and hourly natural gas and hydrogen consumption of the blending scenarios.
# --------------------------------------------------------------------------------------------------
def fuel_figures(run=True):
    __file__ = str(ROOT / 'study/03_fuel/analyze/fuel_figures.py')
    __name__ = '__main__' if run else 'fuel_figures'
    import pandas as pd
    import matplotlib.pyplot as plt
    import os
    import numpy as np
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    SUMMARY_FILE = os.path.join(BASE_DIR, 'data', 'step2_summary_report.csv')
    HOURLY_FILE = os.path.join(BASE_DIR, 'data', 'step2_parametric_results.csv')
    OUTPUT_DIR = os.path.join(BASE_DIR, 'output')
    BASE_DATA_FILE = os.path.join(BASE_DIR, '..', '02_plant', 'data', 'step1_simulation_results.csv')
    plt.rcParams['figure.facecolor'] = 'white'
    plt.rcParams['axes.facecolor'] = 'white'
    plt.rcParams['axes.grid'] = True
    plt.rcParams['grid.alpha'] = 0.3
    plt.rcParams['font.size'] = 10
    plt.rcParams['font.family'] = 'DejaVu Sans'
    plt.rcParams['figure.dpi'] = 300
    COLORS = {'electricity': '#3498db', 'heat': '#e74c3c', 'chp_elec': '#2ecc71', 'chp_heat': '#f39c12', 'efficiency': '#9b59b6', 'ng': '#34495e', 'h2': '#1abc9c', 'grid_import': '#c0392b', 'grid_export': '#27ae60'}

    def plot_monthly_profiles_all():
        print('Grafik 1: Aylık Tüketim (4 Durum) çiziliyor...')
        try:
            df = pd.read_csv(HOURLY_FILE)
        except FileNotFoundError:
            return
        scenarios = [5, 10, 15, 20]
        dates = pd.date_range(start='2024-01-01', periods=8760, freq='h')
        fig, axes = plt.subplots(2, 2, figsize=(14, 10))
        axes = axes.flatten()
        handles, labels = ([], [])
        for i, vol_pct in enumerate(scenarios):
            ax = axes[i]
            sub_df = df[df['Scenario_H2_Vol'] == vol_pct].copy()
            sub_df['Month'] = dates[:len(sub_df)].month_name().str[:3]
            monthly = sub_df.groupby('Month', sort=False)[['H2_Consumption_kg', 'NG_Consumption_m3']].sum().reset_index()
            ax.fill_between(monthly['Month'], monthly['NG_Consumption_m3'], color=COLORS['ng'], alpha=0.3, label='Natural gas (m3)')
            ax.plot(monthly['Month'], monthly['NG_Consumption_m3'], color=COLORS['ng'], linewidth=1.5)
            ax.set_ylabel('Natural gas (m3)', color=COLORS['ng'], fontsize=9, fontweight='bold')
            ax.tick_params(axis='y', labelcolor=COLORS['ng'], labelsize=8)
            ax.tick_params(axis='x', rotation=45, labelsize=8)
            ng_max = monthly['NG_Consumption_m3'].max()
            ax.set_ylim(0, ng_max * 1.15)
            ax2 = ax.twinx()
            ax2.bar(monthly['Month'], monthly['H2_Consumption_kg'], color=COLORS['h2'], alpha=0.6, width=0.6, label='Hydrogen (kg)')
            ax2.set_ylabel('Hydrogen (kg)', color=COLORS['h2'], fontsize=9, fontweight='bold')
            ax2.tick_params(axis='y', labelcolor=COLORS['h2'], labelsize=8)
            h2_max = monthly['H2_Consumption_kg'].max()
            if h2_max > 0:
                ax2.set_ylim(0, h2_max * 1.25)
            else:
                ax2.set_ylim(0, 10)
            ax.set_title(f'Scenario: {vol_pct} vol% H2', fontsize=11, fontweight='bold')
            ax.grid(True, alpha=0.3)
            if i == 0:
                import matplotlib.patches as mpatches
                patch_ng = mpatches.Patch(color=COLORS['ng'], alpha=0.3, label='Natural gas (m3)')
                patch_h2 = mpatches.Patch(color=COLORS['h2'], alpha=0.6, label='Hydrogen (kg)')
                handles = [patch_ng, patch_h2]
        fig.suptitle('Monthly fuel consumption profiles', fontsize=14, fontweight='bold', y=0.98)
        fig.legend(handles=handles, loc='upper center', bbox_to_anchor=(0.5, 0.95), ncol=2, fontsize=9)
        plt.tight_layout(rect=[0, 0, 1, 0.94])
        plt.savefig(os.path.join(OUTPUT_DIR, 'step2_chart2_monthly_consumption_all.png'))
        plt.close()

    def plot_grid_interaction():
        print('Grafik 2: Şebeke Etkileşimi çiziliyor...')
        try:
            df = pd.read_csv(HOURLY_FILE)
        except FileNotFoundError:
            return
        df_base = df[df['Scenario_H2_Vol'] == 0].copy()
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 10), sharex=True)
        hours = df_base['Hour']
        total_import_mwh = df_base['Grid_Import_kW'].sum() / 1000
        ax1.fill_between(hours, df_base['Grid_Import_kW'], color=COLORS['grid_import'], alpha=0.3, label=f'Grid import: {total_import_mwh:,.0f} MWh')
        ax1.plot(hours, df_base['Grid_Import_kW'], color=COLORS['grid_import'], linewidth=0.5)
        ax1.set_ylabel('Grid import (kW)', color=COLORS['grid_import'], fontsize=10, fontweight='bold')
        ax1.tick_params(axis='y', labelcolor=COLORS['grid_import'], labelsize=9)
        ax1.set_title('Annual grid electricity import', fontsize=12, fontweight='bold', pad=10)
        ax1.legend(loc='upper left', frameon=True, fontsize=10)
        ax1.grid(True, alpha=0.3)
        total_export_mwh = df_base['Grid_Export_kW'].sum() / 1000
        ax2.fill_between(hours, df_base['Grid_Export_kW'], color=COLORS['grid_export'], alpha=0.3, label=f'Grid export: {total_export_mwh:,.0f} MWh')
        ax2.plot(hours, df_base['Grid_Export_kW'], color=COLORS['grid_export'], linewidth=0.5)
        ax2.set_xlabel('Hour of year (0-8760)', fontsize=10, fontweight='bold')
        ax2.set_ylabel('Grid export (kW)', color=COLORS['grid_export'], fontsize=10, fontweight='bold')
        ax2.tick_params(axis='y', labelcolor=COLORS['grid_export'], labelsize=9)
        ax2.tick_params(axis='x', labelsize=9)
        ax2.set_title('Annual grid electricity export', fontsize=12, fontweight='bold', pad=10)
        ax2.legend(loc='upper left', frameon=True, fontsize=10)
        ax2.grid(True, alpha=0.3)
        month_starts = [0, 744, 1440, 2184, 2904, 3648, 4368, 5112, 5832, 6576, 7296, 8040]
        month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
        ax2.set_xticks(month_starts)
        ax2.set_xticklabels(month_names, fontsize=9)
        plt.tight_layout()
        plt.savefig(os.path.join(OUTPUT_DIR, 'step2_grid_interaction.png'), dpi=300)
        plt.close()

    def plot_fuel_consumption_table():
        print('Grafik 4: Yakıt Tüketim Tablosu oluşturuluyor...')
        try:
            df = pd.read_csv(SUMMARY_FILE)
        except FileNotFoundError:
            return
        table_data = []
        DENSITY_H2 = 3.0 / 33.33
        for _, row in df.iterrows():
            vol_pct = int(row['H2_Vol_Percent'])
            ng_m3 = row['Total_NG_Consumption_m3']
            h2_kg = row['Total_H2_Consumption_kg']
            h2_m3 = h2_kg / DENSITY_H2 if h2_kg > 0 else 0
            energy_pct = row['H2_Energy_Percent']
            table_data.append([f'{vol_pct}%', f'{ng_m3:,.0f}'.replace(',', '.'), f'{h2_kg:,.0f}'.replace(',', '.'), f'{h2_m3:,.0f}'.replace(',', '.'), f'{energy_pct:.2f}%'])
        columns = ['Senaryo\n(H2 Hacim %)', 'Natural gas consumption\n(m³/yr)', 'Hydrogen consumption\n(kg/yr)', 'Hydrogen consumption\n(m³/yr)', 'H2 energy share (%)']
        fig, ax = plt.subplots(figsize=(10, 4))
        ax.axis('tight')
        ax.axis('off')
        header_color = '#2c3e50'
        row_colors = ['#f8f9fa', '#ffffff']
        table = ax.table(cellText=table_data, colLabels=columns, loc='center', cellLoc='center', colLoc='center')
        table.auto_set_font_size(False)
        table.set_fontsize(10)
        table.scale(1.2, 2.0)
        for (row, col), cell in table.get_celld().items():
            if row == 0:
                cell.set_text_props(weight='bold', color='white')
                cell.set_facecolor(header_color)
                cell.set_edgecolor('white')
                cell.set_height(0.15)
            else:
                cell.set_facecolor(row_colors[row % 2])
                cell.set_edgecolor('#dddddd')
        ax.set_title('Annual fuel consumption', fontweight='bold', pad=20)
        plt.savefig(os.path.join(OUTPUT_DIR, 'step2_fuel_consumption_table.png'), dpi=300, bbox_inches='tight')
        plt.close()

    def plot_fuel_consumption_hourly():
        print('Grafik oluşturuluyor: Saatlik Yakıt Tüketimi (Tüm Senaryolar - Birleşik)...')
        try:
            df_base = pd.read_csv(BASE_DATA_FILE)
            if 'Timestamp' not in df_base.columns:
                df_base['Timestamp'] = pd.date_range(start='2025-01-01', periods=len(df_base), freq='h')
            else:
                df_base['Timestamp'] = pd.to_datetime(df_base['Timestamp'])
            hours = df_base.index
        except FileNotFoundError:
            print(f'Hata: {BASE_DATA_FILE} bulunamadı.')
            return
        LHV_H2_KWH_M3 = 3.0
        LHV_NG_KWH_M3 = 9.5
        LHV_H2_KWH_KG = 33.33
        scenarios = [0.0, 0.05, 0.1, 0.15, 0.2]
        fig, axes = plt.subplots(len(scenarios), 2, figsize=(14, 18), sharex=True, constrained_layout=True)
        fig.suptitle('Hourly fuel consumption by scenario (left: natural gas, right: hydrogen)', fontsize=16)
        for i, vol_frac in enumerate(scenarios):
            pct = int(vol_frac * 100)
            numerator = vol_frac * LHV_H2_KWH_M3
            denominator = numerator + (1 - vol_frac) * LHV_NG_KWH_M3
            energy_frac_h2 = numerator / denominator if denominator > 0 else 0
            total_fuel_kwh = df_base['CHP_Fuel_kW']
            h2_energy_kwh = total_fuel_kwh * energy_frac_h2
            ng_energy_kwh = total_fuel_kwh * (1 - energy_frac_h2)
            h2_flow_kg = h2_energy_kwh / LHV_H2_KWH_KG
            ng_flow_m3 = ng_energy_kwh / LHV_NG_KWH_M3
            total_h2_kg = h2_flow_kg.sum()
            total_ng_m3 = ng_flow_m3.sum()
            ax_ng = axes[i, 0]
            ax_ng.plot(hours, ng_flow_m3, color=COLORS['ng'], linewidth=0.5, alpha=0.9, label=f'Annual: {total_ng_m3:,.0f} m³')
            ax_ng.fill_between(hours, ng_flow_m3, color=COLORS['ng'], alpha=0.3)
            ax_ng.set_ylabel(f'{pct}% H2\nConsumption (m³/h)', fontsize=9)
            ax_ng.grid(True, alpha=0.3)
            max_ng = ng_flow_m3.max()
            if max_ng > 0:
                ax_ng.set_ylim(0, max_ng * 1.15)
            ax_ng.legend(loc='upper left', fontsize=8, framealpha=0.9)
            if i == 0:
                ax_ng.set_title('Natural gas consumption', fontweight='bold')
            ax_h2 = axes[i, 1]
            if vol_frac > 0:
                ax_h2.plot(hours, h2_flow_kg, color=COLORS['h2'], linewidth=0.5, alpha=0.9, label=f'Annual: {total_h2_kg:,.0f} kg')
                ax_h2.fill_between(hours, h2_flow_kg, color=COLORS['h2'], alpha=0.3)
                max_h2 = h2_flow_kg.max()
                if max_h2 > 0:
                    ax_h2.set_ylim(0, max_h2 * 1.15)
                ax_h2.legend(loc='upper left', fontsize=8, framealpha=0.9)
            else:
                pass
            ax_h2.set_ylabel('Consumption (kg/h)', fontsize=9)
            ax_h2.grid(True, alpha=0.3)
            if i == 0:
                ax_h2.set_title('Hydrogen consumption', fontweight='bold')
        axes[-1, 0].set_xlabel('Hour of year (0-8760)')
        axes[-1, 1].set_xlabel('Hour of year (0-8760)')
        plt.savefig(os.path.join(OUTPUT_DIR, 'step2_fuel_consumption_hourly_all_scenarios.png'), dpi=300)
        plt.close()

    def plot_fuel_consumption_monthly():
        print('Grafik oluşturuluyor: Aylık Yakıt Tüketimi (Tüm Senaryolar - Birleşik)...')
        try:
            df_base = pd.read_csv(BASE_DATA_FILE)
            if 'Timestamp' not in df_base.columns:
                df_base['Timestamp'] = pd.date_range(start='2025-01-01', periods=len(df_base), freq='h')
            else:
                df_base['Timestamp'] = pd.to_datetime(df_base['Timestamp'])
        except FileNotFoundError:
            print(f'Hata: {BASE_DATA_FILE} bulunamadı.')
            return
        LHV_H2_KWH_M3 = 3.0
        LHV_NG_KWH_M3 = 9.5
        LHV_H2_KWH_KG = 33.33
        scenarios = [0.0, 0.05, 0.1, 0.15, 0.2]
        months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
        TITLE_PT, LABEL_PT, TICK_PT, NOTE_PT, VALUE_PT = (9.0, 8.0, 7.5, 7.0, 6.0)
        C_NG, C_H2 = ('#5D6D7E', '#48C9B0')
        fig, axes = plt.subplots(len(scenarios), 2, figsize=(7.0, 9.2), sharex=True, constrained_layout=True)
        x = np.arange(12)
        fuel = df_base['CHP_Fuel_kW'].values
        month = df_base['Timestamp'].dt.month.values - 1
        for i, vol_frac in enumerate(scenarios):
            pct = int(round(vol_frac * 100))
            numerator = vol_frac * LHV_H2_KWH_M3
            energy_frac_h2 = numerator / (numerator + (1 - vol_frac) * LHV_NG_KWH_M3)
            ng = np.array([(fuel[month == m] * (1 - energy_frac_h2)).sum() / LHV_NG_KWH_M3 for m in range(12)])
            h2 = np.array([(fuel[month == m] * energy_frac_h2).sum() / LHV_H2_KWH_KG for m in range(12)])
            panels = [(axes[i, 0], ng / 1000, C_NG, '{:.1f}', f'Annual: {ng.sum():,.0f} m$^3$', f'{pct} vol% H$_2$\n(10$^3$ m$^3$)')]
            panels.append((axes[i, 1], h2, C_H2, '{:.0f}', f'Annual: {h2.sum():,.0f} kg', '(kg)'))
            for ax, v, col, fmt, note, ylab in panels:
                ax.bar(x, v, 0.78, color=col)
                for xi, vi in ((a_, b_) for a_, b_ in zip(x, v) if b_ > 0):
                    ax.annotate(fmt.format(vi), (xi, vi), xytext=(0, 1.2), textcoords='offset points', ha='center', va='bottom', fontsize=VALUE_PT)
                ax.set_ylim(0, v.max() * 1.3 if v.max() > 0 else 1.0)
                ax.text(0.015, 0.95, note, transform=ax.transAxes, va='top', ha='left', fontsize=NOTE_PT, bbox=dict(boxstyle='round,pad=0.25', facecolor='white', edgecolor='0.7'))
                ax.set_ylabel(ylab, fontsize=LABEL_PT)
                ax.tick_params(axis='both', labelsize=TICK_PT)
                ax.set_xlim(-0.6, 11.6)
                ax.grid(True, axis='y', alpha=0.3)
                ax.grid(False, axis='x')
                ax.set_axisbelow(True)
        axes[0, 0].set_title('Natural gas (monthly)', fontsize=TITLE_PT)
        axes[0, 1].set_title('Hydrogen (monthly)', fontsize=TITLE_PT)
        for ax in axes[-1]:
            ax.set_xticks(x)
            ax.set_xticklabels(months, fontsize=TICK_PT)
        plt.savefig(os.path.join(OUTPUT_DIR, 'step2_fuel_consumption_monthly_all_scenarios.png'), dpi=300, bbox_inches='tight')
        plt.close()
    if __name__ == '__main__':
        plot_grid_interaction()
        plot_fuel_consumption_hourly()
        plot_fuel_consumption_monthly()
        plot_fuel_consumption_table()
        print('Görselleştirme tamamlandı.')
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 4.1 Load series for HOMER Pro
# Derives the electrical load left to the grid and the hourly hydrogen load of each blending ratio from the plant simulation, and plots both.
# --------------------------------------------------------------------------------------------------
def homer_loads(run=True):
    __file__ = str(ROOT / 'study/04_homer_inputs/analyze/homer_loads.py')
    __name__ = '__main__' if run else 'homer_loads'
    import sys
    import pandas as pd
    import numpy as np
    import os
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches
    from matplotlib.lines import Line2D
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    DATA_DIR = os.path.join(BASE_DIR, 'data')
    OUTPUT_DIR = os.path.join(BASE_DIR, 'output')
    STEP1_FILE = os.path.join(BASE_DIR, '..', '02_plant', 'data', 'step1_simulation_results.csv')
    LHV_H2_KWH_M3 = 3.0
    LHV_NG_KWH_M3 = 9.5
    LHV_H2_KWH_KG = 33.33
    DENSITY_H2_KG_M3 = LHV_H2_KWH_M3 / LHV_H2_KWH_KG
    COLORS = {'ng': '#34495e', 'h2': '#1abc9c', 'grid_import': '#c0392b', 'grid_export': '#27ae60'}

    def setup_directories():
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(OUTPUT_DIR, exist_ok=True)

    def calculate_fuel_consumption(df, h2_vol_pct):
        h2_vol_frac = h2_vol_pct / 100.0
        vol_ng = 1 - h2_vol_frac
        energy_h2 = h2_vol_frac * LHV_H2_KWH_M3
        energy_ng = vol_ng * LHV_NG_KWH_M3
        total_vol_energy = energy_h2 + energy_ng
        h2_energy_frac = energy_h2 / total_vol_energy
        total_fuel_input_kwh = df['CHP_Fuel_kW']
        h2_energy_input_kwh = total_fuel_input_kwh * h2_energy_frac
        ng_energy_input_kwh = total_fuel_input_kwh * (1 - h2_energy_frac)
        h2_consumption_kg = h2_energy_input_kwh / LHV_H2_KWH_KG
        ng_consumption_m3 = ng_energy_input_kwh / LHV_NG_KWH_M3
        return (h2_consumption_kg, ng_consumption_m3)

    def plot_hydrogen_hourly(df, results_dict):
        E_SUB = '$_\\mathrm{e}$'
        MONTH_LAB = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
        DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        month = np.repeat(np.arange(12), np.array(DAYS) * 24)
        COLS = {5: '#a9dfd8', 10: '#5fc9bc', 15: '#27ae8f', 20: '#117a65'}
        DARK = {5: '#117a65', 10: '#117a65', 15: '#0e6655', 20: '#0b5345'}
        TITLE_PT, LABEL_PT, TICK_PT, LEG_PT = (9.0, 8.5, 7.5, 7.5)
        ML = [m_[0] for m_ in MONTH_LAB]
        starts = np.concatenate([[0], np.cumsum(DAYS)[:-1]]) * 24
        blends = sorted((p for p in results_dict if p > 0))
        fig, ax = plt.subplots(figsize=(7.0, 3.3), constrained_layout=True)
        ins = ax.inset_axes([0.585, 0.585, 0.405, 0.385])
        hours = np.arange(8760)
        for pct in sorted(blends, reverse=True):
            h2 = np.asarray(results_dict[pct]['h2'])[:8760]
            ax.fill_between(hours, 0, h2, step='mid', color=COLS[pct], linewidth=0.0, label='%d vol%% H$_2$: %s kg/yr, peak %.2f kg/h' % (pct, '{:,.0f}'.format(h2.sum()), h2.max()))
        ax.set_ylabel('Hydrogen load (kg/h)', fontsize=LABEL_PT)
        ax.set_xticks(starts)
        ax.set_xticklabels(ML, fontsize=TICK_PT, ha='left')
        ax.tick_params(axis='y', labelsize=TICK_PT)
        ax.grid(True, alpha=0.3)
        ax.set_xlim(0, 8760)
        top = max((np.asarray(results_dict[p]['h2'])[:8760].max() for p in blends))
        ax.set_ylim(0, top * 2.05)
        width = 0.2
        for k, pct in enumerate(blends):
            h2 = np.asarray(results_dict[pct]['h2'])[:8760]
            m = np.array([h2[month == i].sum() for i in range(12)])
            ins.bar(np.arange(12) + (k - 1.5) * width, m, width, color=COLS[pct], alpha=0.95)
        ins.set_ylabel('Monthly (kg)', fontsize=7.0, labelpad=2)
        ins.set_xticks(np.arange(12))
        ins.set_xticklabels(ML, fontsize=6.5)
        ins.tick_params(axis='both', labelsize=6.5, length=2, pad=1.5)
        ins.set_facecolor('white')
        ins.set_xlim(-0.6, 11.6)
        ins.grid(True, axis='y', alpha=0.3)
        ins.set_axisbelow(True)
        h, l = ax.get_legend_handles_labels()
        ax.legend(h[::-1], l[::-1], loc='upper left', ncol=1, fontsize=7.0, framealpha=0.95, handlelength=1.4, borderaxespad=0.5)
        plot_path = os.path.join(OUTPUT_DIR, 'step3_hydrogen_hourly.png')
        plt.savefig(plot_path, dpi=300, bbox_inches='tight')
        print('Gorsel olusturuldu: ' + plot_path)
        plt.close(fig)

    def main():
        setup_directories()
        print(f'Veri okunuyor: {STEP1_FILE}')
        if not os.path.exists(STEP1_FILE):
            print('HATA: Step 1 veri dosyası bulunamadı.')
            return
        df = pd.read_csv(STEP1_FILE)
        if 'Total_Grid_Import_kW' in df.columns:
            df['Homer_Load_Input_kW'] = df['Total_Grid_Import_kW']
        else:
            base_deficit = (df['Elec_Demand_kW'] - df['CHP_Elec_Gen_kW']).clip(lower=0)
            surplus = (df['CHP_Elec_Gen_kW'] - df['Elec_Demand_kW']).clip(lower=0)
            boiler_from_surplus = np.minimum(df['Boiler_Total_Load_kW'], surplus)
            boiler_from_grid = df['Boiler_Total_Load_kW'] - boiler_from_surplus
            df['Homer_Load_Input_kW'] = base_deficit + boiler_from_grid
            df['Boiler_From_Surplus_kW'] = boiler_from_surplus
        if 'Base_Elec_Surplus_kW' in df.columns:
            df['Homer_Net_Grid_Sales_kW'] = df['Base_Elec_Surplus_kW']
        else:
            surplus = (df['CHP_Elec_Gen_kW'] - df['Elec_Demand_kW']).clip(lower=0)
            boiler_from_surplus = np.minimum(df['Boiler_Total_Load_kW'], surplus)
            df['Homer_Net_Grid_Sales_kW'] = surplus - boiler_from_surplus
        df['Homer_Net_Grid_Sales_kW'] = df['Homer_Net_Grid_Sales_kW'].clip(lower=0)
        p_elec = os.path.join(DATA_DIR, 'homer_electric_load.csv')
        p_grid = os.path.join(DATA_DIR, 'homer_net_grid_sales_gen.csv')
        df[['Homer_Load_Input_kW']].to_csv(p_elec, index=False, header=['Grid Import Load (kW)'])
        df[['Homer_Net_Grid_Sales_kW']].to_csv(p_grid, index=False, header=['Net Excess Gen (kW)'])
        print('Elektrik CSV dosyaları oluşturuldu.')
        scenarios = [0, 5, 10, 15, 20]
        results_dict = {}
        for pct in scenarios:
            h2_kg, ng_m3 = calculate_fuel_consumption(df, pct)
            results_dict[pct] = {'h2': h2_kg, 'ng': ng_m3}
            if pct > 0:
                csv_name = f'homer_hydrogen_load_{pct}.csv'
                p_h2 = os.path.join(DATA_DIR, csv_name)
                pd.DataFrame({f'Hydrogen Load {pct}% (kg)': h2_kg}).to_csv(p_h2, index=False)
                print(f'H2 CSV Oluşturuldu: {csv_name}')
        E_SUB = '$_\\mathrm{e}$'
        sys.path.insert(0, os.path.join(BASE_DIR, '..', '02_plant', 'analyze'))
        draw = figure_layout(run=False).draw
        imp = df['Homer_Load_Input_kW'].values
        exp = df['Homer_Net_Grid_Sales_kW'].values
        draw(len(df), [dict(res=imp, colour='#c0392b', dark='#922b21', sub=E_SUB, title='Grid import left after the CHP unit (HOMER electric load)', ylab='Grid import', note=f'{imp.sum() / 1000:,.1f} MWh{E_SUB}/yr, peak {imp.max():.1f} kW{E_SUB}\nCHP surplus (not sold): {exp.sum():,.1f} kWh{E_SUB}/yr')], os.path.join(OUTPUT_DIR, 'step3_electric_analysis.png'))
        plot_hydrogen_hourly(df, results_dict)
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 5.1 Writing series into HOMER Pro model files
# Functions that write load series into a HOMER Pro model file.
# --------------------------------------------------------------------------------------------------
def homer_load_writer(run=True):
    __file__ = str(ROOT / 'study/04_homer_inputs/analyze/homer_load_writer.py')
    __name__ = '__main__' if run else 'homer_load_writer'
    import os
    import re
    import shutil
    import sys
    import zipfile
    from datetime import datetime, timezone
    HERE = os.path.dirname(os.path.abspath(__file__))
    STEP3 = os.path.dirname(HERE)
    CASE = os.path.dirname(STEP3)
    DATA = os.path.join(STEP3, 'data')
    PROJECTS = os.path.join(CASE, '05_homer_models')
    SCENARIOS = {5: '5deneme.homer', 10: '10deneme .homer', 15: '15deneme.homer', 20: '20deneme.homer'}

    def series(path, header=True):
        with open(path, encoding='utf-8-sig') as f:
            rows = [l.strip() for l in f if l.strip()]
        if header:
            rows = rows[1:]
        v = [float(r.split(',')[0]) for r in rows]
        if len(v) != 8760:
            raise SystemExit('%s: 8760 deger bekleniyordu, %d bulundu' % (os.path.basename(path), len(v)))
        return v

    def block(xml, start, open_tag, close_tag):
        a = xml.find(open_tag, start)
        b = xml.find(close_tag, a)
        if a < 0 or b < 0:
            raise SystemExit('bolum bulunamadi: ' + open_tag)
        return (a + len(open_tag), b)

    def put_series(xml, anchor, values, tag, open_tag='<DataTimeSeries>', close_tag='</DataTimeSeries>', indent=10):
        i = xml.find(anchor)
        if i < 0:
            raise SystemExit('capa bulunamadi: ' + anchor)
        a, b = block(xml, i, open_tag, close_tag)
        pad = ' ' * indent
        body = '\n' + '\n'.join(('%s<a:%s>%.8f</a:%s>' % (pad, tag, v, tag) for v in values)) + '\n' + ' ' * (indent - 2)
        return xml[:a] + body + xml[b:]

    def put_decimal(xml, anchor, value):
        i = xml.find(anchor)
        a, b = block(xml, i, '<ScaledAnnualAverageSensitivity', '</ScaledAnnualAverageSensitivity>')
        seg = xml[a:b]
        new = re.sub('<decimal>[^<]*</decimal>', '<decimal>%.10f</decimal>' % value, seg, count=1)
        return xml[:a] + new + xml[b:]

    def put_text(xml, anchor, open_tag, close_tag, text):
        i = xml.find(anchor)
        a, b = block(xml, i, open_tag, close_tag)
        return xml[:a] + text + xml[b:]

    def rewrite_zip(path, new_problem):
        tmp = path + '.tmp'
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == 'problem':
                    data = new_problem.encode('utf-8-sig')
                dst.writestr(item, data)
        os.replace(tmp, path)

    def main():
        dry = '--dry-run' in sys.argv
        elec = series(os.path.join(DATA, 'homer_electric_load.csv'))
        sales = series(os.path.join(DATA, 'homer_net_grid_sales_gen.csv'))
        stamp = datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT')
        backup = os.path.join(PROJECTS, '_yedek_' + datetime.now().strftime('%Y%m%d_%H%M%S'))
        if not dry:
            os.makedirs(backup, exist_ok=True)
        p_elec = os.path.join(DATA, 'homer_electric_load.csv')
        p_sales = os.path.join(DATA, 'homer_net_grid_sales_gen.csv')
        for pct, fname in SCENARIOS.items():
            path = os.path.join(PROJECTS, fname)
            h2_path = os.path.join(DATA, 'homer_hydrogen_load_%d.csv' % pct)
            h2 = series(h2_path)
            if not dry:
                shutil.copy2(path, os.path.join(backup, fname))
            xml = zipfile.ZipFile(path).read('problem').decode('utf-8-sig')
            xml = put_series(xml, '<Name>Electric Load #1</Name>', elec, 'float')
            xml = put_decimal(xml, '<Name>Electric Load #1</Name>', sum(elec) / 365.0)
            xml = put_series(xml, '<Name>Hydrogen Load</Name>', h2, 'float')
            xml = put_decimal(xml, '<Name>Hydrogen Load</Name>', sum(h2) / 365.0)
            xml = put_series(xml, '<Name>Power Output</Name>', sales, 'decimal', '<TimeSeriesData>', '</TimeSeriesData>', 8)
            xml = put_decimal(xml, '<Name>Power Output</Name>', sum(sales) / 8760.0)
            note = 'File: ' + p_sales + '\nTime step: 60 min\nImported on: ' + stamp
            xml = put_text(xml, '<Name>Power Output</Name>', '<DataSourceDescriptionTimeSeries>', '</DataSourceDescriptionTimeSeries>', note)
            xml = put_text(xml, '<Name>Power Output</Name>', '<TimeSeriesFileName>', '</TimeSeriesFileName>', p_sales)
            print('  %%%-3d %-16s elektrik %s kWh  H2 %s kg  fazla %s kWh' % (pct, fname.strip(), '{:,.0f}'.format(sum(elec)), '{:,.0f}'.format(sum(h2)), '{:,.0f}'.format(sum(sales))))
            if not dry:
                rewrite_zip(path, xml)
        if dry:
            print('\n  --dry-run: hicbir dosya yazilmadi')
        else:
            print('\n  yedek: ' + backup)
            print("  HOMER'da dort projeyi acip yeniden hesaplayin;")
            print('  kayitli sonuclar bilerek eski birakildi.')
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 5.2 HOMER Pro model files
# Cost, tariff and equipment inputs of the study, search spaces and sensitivity values; builds the model files of the five cases (0, 5, 10, 15 and 20 vol%).
# --------------------------------------------------------------------------------------------------
def homer_model_files(run=True):
    __file__ = str(ROOT / 'study/05_homer_models/main/homer_model_files.py')
    __name__ = '__main__' if run else 'homer_model_files'
    import re
    import sys
    import zipfile
    from pathlib import Path
    HERE = Path(__file__).resolve().parent
    SRC = HERE.parent
    STEP3 = HERE.parents[1] / '04_homer_inputs'
    sys.path.insert(0, str(STEP3 / 'analyze'))
    put_decimal = homer_load_writer(run=False).put_decimal
    put_series = homer_load_writer(run=False).put_series
    put_text = homer_load_writer(run=False).put_text
    series = homer_load_writer(run=False).series
    STEP3_DATA = STEP3 / 'data'
    HHV_H2 = 39.4
    SEC_BASE = 67.6
    SEC_HIGH = 54.5
    SEC_LOW = 67.6 + 17.0
    EFF_BASE = round(100 * HHV_H2 / SEC_BASE, 1)
    EFF_HIGH = round(100 * HHV_H2 / SEC_HIGH, 1)
    EFF_LOW = round(100 * HHV_H2 / SEC_LOW, 1)
    EFF_FIRST = 85.0
    EFF_SENS = [EFF_BASE, EFF_HIGH, EFF_LOW]
    MIN_LOAD = 35
    ELY_CAPEX = 1900
    TANK_CAPEX = round(600 * 1.1543)
    TANK_CAPEX_MULT = [1]
    PV_CAPEX = 1095
    CONV_CAPEX = 285
    PV_OM = round(0.01 * PV_CAPEX, 2)
    PV_EFF = 24.43
    CONV_OM = round(0.01 * CONV_CAPEX, 2)
    ELY_OM = round(0.03 * ELY_CAPEX, 2)
    STACK_HOURS = 50000
    STACK_COST_SHARE = 0.11
    ELY_REPLACEMENT = round(STACK_COST_SHARE * ELY_CAPEX)
    OPT_FLH = {5: 2484, 10: 2567, 15: 5317, 20: 7375}
    STACK_YEARS = 7
    ELY_LIFE = {r: STACK_YEARS for r in OPT_FLH}
    TANK_OM = round(0.01 * TANK_CAPEX, 2)
    PV_SPACE = [0, 125, 250, 350]
    PV_MAX = max(PV_SPACE)
    TANK_SPACE = list(range(0, 120, 20))
    CONV_SPACE = [0, 90, 180, 250]
    ELY_COMMON = list(range(20, 180, 20))
    ELY_SPACE = {0: [0], 5: ELY_COMMON, 10: ELY_COMMON, 15: ELY_COMMON, 20: ELY_COMMON}
    ELY_CAPEX_MULT = [1, round(2500 / ELY_CAPEX, 4)]
    PV_CAPEX_MULT = [1, round(800 / PV_CAPEX, 4)]
    CONV_CAPEX_MULT = [1]
    DISCOUNT = [10.09, 7.5]
    INFLATION = 0
    USD_TRY = 44.5107
    IMPORT = round((326.2024 + 208.1065) / 100 / USD_TRY, 4)
    EXPORT_NET = round((326.2024 - 65.6008) / 100 / USD_TRY, 4)
    EXPORT_GROSS = round(326.2024 / 100 / USD_TRY, 4)
    SELLBACK = [EXPORT_NET, EXPORT_GROSS]
    HOMER_SENS_ONLY_EFFICIENCY = False
    if HOMER_SENS_ONLY_EFFICIENCY:
        STEP4_SENS = dict(ely_capex_mult=ELY_CAPEX_MULT, pv_capex_mult=PV_CAPEX_MULT, conv_capex_mult=CONV_CAPEX_MULT, discount=DISCOUNT, sellback=SELLBACK)
        ELY_CAPEX_MULT, PV_CAPEX_MULT, CONV_CAPEX_MULT = ([1], [1], [1])
        DISCOUNT, SELLBACK = (DISCOUNT[:1], SELLBACK[:1])
    GRID_CO2_G = 465
    H2_MAX_UNMET = 0.1
    RATIOS = [0, 5, 10, 15, 20]

    def source_file(ratio):
        stem = 5 if ratio == 0 else ratio
        hits = [p for p in SRC.glob('*.homer') if p.name.startswith(f'{stem}deneme')]
        if len(hits) != 1:
            raise SystemExit(f'source file for {stem} % not found uniquely: {hits}')
        return hits[0]

    def section(text, name):
        m = re.search('\\r?\\n  <%s[ >].*?\\r?\\n  </%s>' % (name, name), text, re.S)
        if not m:
            raise SystemExit(f'section {name} not found')
        return m

    def sub_once(text, pattern, repl, what, count=1):
        new, n = re.subn(pattern, repl, text, flags=re.S)
        if n != count:
            raise SystemExit(f'{what}: expected {count} replacement(s), made {n}')
        return new

    def decimals(values, indent):
        nl = '\r\n' if '\r\n' in indent else '\n'
        pad = indent.replace('\r', '').replace('\n', '')
        return ''.join((f'{nl}{pad}  <decimal>{v}</decimal>' for v in values)) + f'{nl}{pad}'

    def set_list(sec, tag, values, what):
        pat = '(\\r?\\n[ ]*)(<%s[^>]*>)(.*?)(</%s>)' % (tag, tag)
        m = re.search(pat, sec, re.S)
        if not m:
            raise SystemExit(f'{what}: <{tag}> not found')
        body = decimals(values, m.group(1))
        return sec[:m.start()] + m.group(1) + m.group(2) + body + m.group(4) + sec[m.end():]

    def put_loads(text, ratio):
        elec = series(str(STEP3_DATA / 'homer_electric_load.csv'))
        h2 = series(str(STEP3_DATA / f'homer_hydrogen_load_{(5 if ratio == 0 else ratio)}.csv'))
        text = put_series(text, '<Name>Electric Load #1</Name>', elec, 'float')
        text = put_decimal(text, '<Name>Electric Load #1</Name>', sum(elec) / 365.0)
        text = put_series(text, '<Name>Hydrogen Load</Name>', h2, 'float')
        text = put_decimal(text, '<Name>Hydrogen Load</Name>', sum(h2) / 365.0)
        return align_load_year(text)

    def remove_chp_surplus_source(text):
        for name in ('Customs', 'CustomResources'):
            m = section(text, name)
            nl = '\r\n' if m.group(0).startswith('\r\n') else '\n'
            text = text[:m.start()] + f'{nl}  <{name} />' + text[m.end():]
        if '<Name>Power Output</Name>' in text or 'Non-renewable Power Source' in text:
            raise SystemExit('CHP-surplus source still present')
        return text

    def align_load_year(text):
        year = re.search('<SystemControl[^>]*>.*?<Year>(\\d+)</Year>', text, re.S).group(1)
        m = section(text, 'LoadFancy')
        s = re.sub('<Year>\\d+</Year>', f'<Year>{year}</Year>', m.group(0))
        s = re.sub('<DataYear>\\d+</DataYear>', f'<DataYear>{year}</DataYear>', s)

        def copy_series(d):
            data = re.search('<DataTimeSeries>(.*?)</DataTimeSeries>', d.group(0), re.S).group(1)
            return re.sub('<TimeSeries>.*?</TimeSeries>', lambda _: f'<TimeSeries>{data}</TimeSeries>', d.group(0), flags=re.S)
        s = re.sub('<Data z:Id="[^"]*" xmlns="" i:type="Imported">.*?</Data>', copy_series, s, flags=re.S)
        return text[:m.start()] + s + text[m.end():]

    def unscale_resources(text):
        for name, per_day in (('SolarResources', 24.0), ('TemperatureResources', 1.0)):
            m = section(text, name)
            s = m.group(0)
            if '<IsTimeSeriesData>true</IsTimeSeriesData>' not in s:
                raise SystemExit(f'{name}: time series expected')
            ts = re.search('<TimeSeriesData>(.*?)</TimeSeriesData>', s, re.S).group(1)
            v = [float(x) for x in re.findall('<a:decimal>([^<]*)</a:decimal>', ts)]
            if len(v) != 8760:
                raise SystemExit(f'{name}: {len(v)} values')
            s = set_list(s, 'ScaledAnnualAverageSensitivity', [round(sum(v) / len(v) * per_day, 6)], name)
            src = 'homer_solar_ghi_tmyx.csv (kW/m2)' if name == 'SolarResources' else 'homer_temperature_tmyx.csv (degC)'
            s = re.sub('<DataSourceDescriptionTimeSeries>.*?</DataSourceDescriptionTimeSeries>', lambda _: f'<DataSourceDescriptionTimeSeries>File: {src}, from TUR_AL_Antalya.AP.173000_TMYx.2009-2023.epw (step0). Time step: 60 min</DataSourceDescriptionTimeSeries>', s, count=1, flags=re.S)
            text = text[:m.start()] + s + text[m.end():]
        return text

    def set_h2_max_unmet(text):
        i = text.index('<Name>Hydrogen Load</Name>')
        j = text.index('</LoadBase>', i)
        s = set_list(text[i:j], 'MaximumUnmetLoadSensitivity', [H2_MAX_UNMET], 'hydrogen maximum unmet load')
        return text[:i] + s + text[j:]

    def edit(text, ratio):
        h2 = ratio != 0
        text = put_loads(text, ratio)
        text = unscale_resources(text)
        if h2:
            text = set_h2_max_unmet(text)
        m = section(text, 'Electrolyzer')
        s = m.group(0)
        s = sub_once(s, '<Initial>865</Initial>', f'<Initial>{ELY_CAPEX}</Initial>', 'ely capital')
        s = sub_once(s, '<Replacement>865</Replacement>', f'<Replacement>{ELY_REPLACEMENT}</Replacement>', 'ely replacement')
        if h2:
            s = set_list(s, 'LifetimeSensitivity', [ELY_LIFE[ratio]], 'ely lifetime (stack interval)')
        s = sub_once(s, '<Operating>50</Operating>', f'<Operating>{ELY_OM}</Operating>', 'ely O&M')
        s = set_list(s, 'CapacityOptimization', ELY_SPACE[ratio], 'ely space')
        s = set_list(s, 'EfficiencySensitivity', EFF_SENS if h2 else [EFF_BASE], 'ely efficiency')
        s = set_list(s, 'MinimumLoadRatioSensitivity', [MIN_LOAD], 'ely minimum load')
        if h2:
            s = set_list(s, 'CapitalCostMultiplierSensitivity', ELY_CAPEX_MULT, 'ely capital multiplier')
        s = sub_once(s, '<Efficiency>85</Efficiency>', f'<Efficiency>{EFF_BASE}</Efficiency>', 'ely table', count=2)
        s = sub_once(s, '<IsAc>false</IsAc>', '<IsAc>true</IsAc>', 'ely bus')
        text = text[:m.start()] + s + text[m.end():]
        m = section(text, 'HydrogenTank')
        s = m.group(0)
        s = sub_once(s, '<Initial>383</Initial>', f'<Initial>{TANK_CAPEX}</Initial>', 'tank capital')
        s = sub_once(s, '<Replacement>383</Replacement>', f'<Replacement>{TANK_CAPEX}</Replacement>', 'tank replacement')
        s = sub_once(s, '<Operating>3\\.83</Operating>', f'<Operating>{TANK_OM}</Operating>', 'tank O&M')
        if h2:
            s = set_list(s, 'CapitalCostMultiplierSensitivity', TANK_CAPEX_MULT, 'tank capital multiplier')
        s = set_list(s, 'CapacityOptimization', TANK_SPACE if h2 else [0], 'tank space')
        s = set_list(s, 'RelativeTankLevelSensitivity', [TANK_INITIAL], 'tank initial level')
        s = re.sub('<UseAbsoluteTankLevel>\\w+</UseAbsoluteTankLevel>', '<UseAbsoluteTankLevel>false</UseAbsoluteTankLevel>', s)
        if '<UseAbsoluteTankLevel>false</UseAbsoluteTankLevel>' not in s:
            raise SystemExit('UseAbsoluteTankLevel not found')
        text = text[:m.start()] + s + text[m.end():]
        m = section(text, 'Converter')
        s = m.group(0)
        s = sub_once(s, '<UpperBound>\\d+</UpperBound>', f'<UpperBound>{PV_MAX}</UpperBound>', 'converter bound')
        s = sub_once(s, '<Operating>10</Operating>', f'<Operating>{CONV_OM}</Operating>', 'converter O&M')
        s = sub_once(s, '<Initial>300</Initial>', f'<Initial>{CONV_CAPEX}</Initial>', 'converter capital')
        s = sub_once(s, '<Replacement>300</Replacement>', f'<Replacement>{CONV_CAPEX}</Replacement>', 'converter replacement')
        s = set_list(s, 'CapitalCostMultiplierSensitivity', CONV_CAPEX_MULT, 'converter capital multiplier')
        s = sub_once(s, '<UseOptimizer>true</UseOptimizer>', '<UseOptimizer>false</UseOptimizer>', 'converter optimiser')
        s = set_list(s, 'CapacityOptimization', CONV_SPACE, 'converter space')
        text = text[:m.start()] + s + text[m.end():]
        text = remove_chp_surplus_source(text)
        m = section(text, 'Pvs')
        s = m.group(0)
        s = sub_once(s, '(<EfficiencyAtStcSensitivity[^>]*>\\s*<decimal>)18\\.40(</decimal>)', lambda k: f'{k.group(1)}{PV_EFF}{k.group(2)}', 'pv efficiency')
        i = s.index('<Name>Size</Name>')
        head, tail = (s[:i], s[i:])
        head = set_list(head, 'CapitalMultiplier', PV_CAPEX_MULT, 'pv capital multiplier')
        head = sub_once(head, '<Operating>5</Operating>', f'<Operating>{PV_OM}</Operating>', 'pv O&M')
        head = sub_once(head, '<Initial>800</Initial>', f'<Initial>{PV_CAPEX}</Initial>', 'pv capital')
        head = sub_once(head, '<Replacement>750</Replacement>', f'<Replacement>{PV_CAPEX}</Replacement>', 'pv replacement')
        tail = sub_once(tail, '<UpperBound>\\d+</UpperBound>', f'<UpperBound>{PV_MAX}</UpperBound>', 'pv bound')
        tail = set_list(tail, 'Values', PV_SPACE, 'pv space')
        tail = sub_once(tail, '<UseOptimizer>(true|false)</UseOptimizer>', '<UseOptimizer>false</UseOptimizer>', 'pv optimiser')
        text = text[:m.start()] + head + tail + text[m.end():]
        m = section(text, 'Grid')
        s = m.group(0)
        s = set_list(s, 'GridPowerPriceSensitivity', [IMPORT], 'grid price')
        s = set_list(s, 'SellbackRateSensitivity', SELLBACK, 'sellback')
        s = set_list(s, 'EmissionsFactorCo2Sensitivity', [GRID_CO2_G], 'grid CO2')
        text = text[:m.start()] + s + text[m.end():]
        m = section(text, 'SimulationParameters')
        s = set_list(m.group(0), 'InterestRateSensitivity', DISCOUNT, 'discount rate')
        s = set_list(s, 'InflationRateSensitivity', [INFLATION], 'inflation rate')
        text = text[:m.start()] + s + text[m.end():]
        if not h2:
            text = remove_hydrogen_system(text)
        return text

    def remove_hydrogen_system(text):
        for name in ('Electrolyzer', 'HydrogenTank'):
            m = section(text, name)
            nl = '\r\n' if m.group(0).startswith('\r\n') else '\n'
            text = text[:m.start()] + f'{nl}  <{name} i:nil="true" />' + text[m.end():]
        text = sub_once(text, '\\r?\\n    <LoadBase z:Id="[^"]*" xmlns="" i:type="Hydrogen">.*?\\r?\\n    </LoadBase>', '', 'hydrogen load element')
        if 'Hydrogen Load' in text or '<Electrolyzer z:Id' in text or '<HydrogenTank z:Id' in text:
            raise SystemExit('hydrogen system still present in the PV-only file')
        return text
    TANK_INITIAL = 50
    OUT_DIR = HERE

    def build(ratio):
        src = source_file(ratio)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out = OUT_DIR / f'{ratio}.homer'
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == 'problem':
                    bom = data.startswith(b'\xef\xbb\xbf')
                    text = data[3:].decode('utf-8') if bom else data.decode('utf-8')
                    text = edit(text, ratio)
                    data = (b'\xef\xbb\xbf' if bom else b'') + text.encode('utf-8')
                zout.writestr(item, data)
        return out

    def read_back(path):
        with zipfile.ZipFile(path) as z:
            t = z.read('problem').decode('utf-8-sig')

        def g(sec, pat):
            m = re.search('\\r?\\n  <%s[ >].*?\\r?\\n  </%s>' % (sec, sec), t, re.S)
            if not m:
                return 'yok'
            r = re.search(pat, m.group(0), re.S)
            return re.sub('\\s+', ' ', re.sub('</?decimal>', ' ', r.group(1))).strip() if r else '?'
        pv = section(t, 'Pvs').group(0)
        pv = pv[pv.index('<Name>Size</Name>'):]
        pv_vals = re.sub('\\s+', ' ', re.sub('</?decimal>', ' ', re.search('<Values[^>]*>(.*?)</Values>', pv, re.S).group(1))).strip()
        ely = g('Electrolyzer', '<CapacityOptimization[^>]*>(.*?)</CapacityOptimization>').split()
        tank = g('HydrogenTank', '<CapacityOptimization[^>]*>(.*?)</CapacityOptimization>').split()
        cases = 1
        for key, pat in (('Electrolyzer', 'EfficiencySensitivity'), ('Electrolyzer', 'CapitalCostMultiplierSensitivity'), ('Pvs', 'CapitalMultiplier'), ('SimulationParameters', 'InterestRateSensitivity'), ('Grid', 'SellbackRateSensitivity'), ('Converter', 'CapitalCostMultiplierSensitivity'), ('HydrogenTank', 'CapitalCostMultiplierSensitivity')):
            cases *= len(g(key, '<%s[^>]*>(.*?)</%s>' % (pat, pat)).split())
        return {'pv': pv_vals, 'pv_opt': re.search('<UseOptimizer>(\\w+)</UseOptimizer>', pv).group(1), 'eff': g('Electrolyzer', '<EfficiencySensitivity[^>]*>(.*?)</EfficiencySensitivity>'), 'minload': g('Electrolyzer', '<MinimumLoadRatioSensitivity[^>]*>(.*?)</MinimumLoadRatioSensitivity>'), 'ely$': g('Electrolyzer', '<Initial>(.*?)</Initial>'), 'ely_mult': g('Electrolyzer', '<CapitalCostMultiplierSensitivity[^>]*>(.*?)</CapitalCostMultiplierSensitivity>'), 'ely': f'{ely[0]}-{ely[-1]}', 'tank$': g('HydrogenTank', '<Initial>(.*?)</Initial>'), 'tank': f'{tank[0]}-{tank[-1]}', 'pv_mult': g('Pvs', '<CapitalMultiplier[^>]*>(.*?)</CapitalMultiplier>'), 'disc': g('SimulationParameters', '<InterestRateSensitivity[^>]*>(.*?)</InterestRateSensitivity>'), 'ely_ac': g('Electrolyzer', '<IsAc>(\\w+)</IsAc>'), 'chp_ac': g('Customs', '<IsAc>(\\w+)</IsAc>'), 'conv': g('Converter', '<CapacityOptimization[^>]*>(.*?)</CapacityOptimization>'), 'conv_opt': g('Converter', '<UseOptimizer>(\\w+)</UseOptimizer>'), 'price': g('Grid', '<GridPowerPriceSensitivity[^>]*>(.*?)</GridPowerPriceSensitivity>'), 'sell': g('Grid', '<SellbackRateSensitivity[^>]*>(.*?)</SellbackRateSensitivity>'), 'co2': g('Grid', '<EmissionsFactorCo2Sensitivity[^>]*>(.*?)</EmissionsFactorCo2Sensitivity>'), 'h2': g('LoadFancy', '<Name>Hydrogen Load</Name>.*?<ScaledAnnualAverageSensitivity[^>]*>(.*?)</ScaledAnnualAverageSensitivity>'), 'h2_sum': round(sum((float(v) for v in re.findall('<a:float>([^<]*)</a:float>', re.search('<Name>Hydrogen Load</Name>.*?<DataTimeSeries>(.*?)</DataTimeSeries>', t, re.S).group(1)))), 1) if '<Name>Hydrogen Load</Name>' in t else 'yok', 'loads': re.findall('<LoadBase z:Id="[^"]*" xmlns="" i:type="(\\w+)">', t), 'ely_tag': re.search('\\n  <Electrolyzer[^>]*>', t).group(0).strip(), 'tank_tag': re.search('\\n  <HydrogenTank[^>]*>', t).group(0).strip(), 'elec': re.sub('</?decimal>|\\s+', ' ', re.search('<Name>Electric Load #1</Name>.*?<ScaledAnnualAverageSensitivity[^>]*>(.*?)</ScaledAnnualAverageSensitivity>', t, re.S).group(1)).strip(), 'chp_source': re.search('\\n  <Customs[^>]*>', t).group(0).strip(), 'tank_init': g('HydrogenTank', '<RelativeTankLevelSensitivity[^>]*>(.*?)</RelativeTankLevelSensitivity>'), 'load_years': re.findall('<Year>(\\d+)</Year>', section(t, 'LoadFancy').group(0)), 'data_years': re.findall('<DataYear>(\\d+)</DataYear>', section(t, 'LoadFancy').group(0)), 'h2_max_unmet': re.sub('\\s|</?decimal>', '', re.search('<Name>Hydrogen Load</Name>.*?<MaximumUnmetLoadSensitivity[^>]*>(.*?)</MaximumUnmetLoadSensitivity>', t, re.S).group(1)) if '<Name>Hydrogen Load</Name>' in t else 'yok', 'ts_equals_data': [re.search('<DataTimeSeries>(.*?)</DataTimeSeries>', d, re.S).group(1) == re.search('<TimeSeries>(.*?)</TimeSeries>', d, re.S).group(1) for d in re.findall('i:type="Imported">.*?</Data>', section(t, 'LoadFancy').group(0), re.S)], 'solar_avg': g('SolarResources', '<ScaledAnnualAverageSensitivity[^>]*>(.*?)</ScaledAnnualAverageSensitivity>'), 'temp_avg': g('TemperatureResources', '<ScaledAnnualAverageSensitivity[^>]*>(.*?)</ScaledAnnualAverageSensitivity>'), 'cases': cases}
    if __name__ == '__main__':
        import argparse
        sys.stdout.reconfigure(encoding='utf-8')
        ap = argparse.ArgumentParser()
        ap.add_argument('ratios', nargs='*', type=int)
        ap.add_argument('--tank-initial', type=float, default=50, help='initial tank level, %% of capacity')
        ap.add_argument('--out', default=None, help='output folder (default: tank50/ or tank0/ by --tank-initial)')
        a = ap.parse_args()
        TANK_INITIAL = a.tank_initial
        OUT_DIR = Path(a.out) if a.out else HERE / f'tank{int(a.tank_initial)}'
        for ratio in a.ratios or RATIOS:
            out = build(ratio)
            print(out.name, read_back(out))
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# 6.1 Costs, emissions and the effect of hydrogen
# Evaluates the HOMER Pro results: operational expenditure, total net present cost, net CO2 emissions, effect of hydrogen relative to the grid-PV system, levelised cost of hydrogen, sensitivity cases, and writes the result tables and figures.
# --------------------------------------------------------------------------------------------------
def evaluation(run=True):
    __file__ = str(ROOT / 'study/06_evaluation/analyze/evaluation.py')
    __name__ = '__main__' if run else 'evaluation'
    import sys
    from pathlib import Path
    import numpy as np
    import pandas as pd
    CS = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(CS / '05_homer_models' / 'main'))
    sys.path.insert(0, str(CS / '02_plant' / 'analyze'))
    H = homer_model_files(run=False)
    PRICE_NG_USD_M3 = plant_simulation(run=False).PRICE_NG_USD_M3
    DATA = CS / '06_evaluation' / 'data' / 'main' / 'tank0'
    OUT = CS / '06_evaluation' / 'output' / 'main'
    RATIOS = H.RATIOS
    LIFE = 25
    C_NG = PRICE_NG_USD_M3
    C_IMPORT = H.IMPORT
    F_NG = 1.919
    F_GRID = H.GRID_CO2_G / 1000
    F_GRID_HIGH = 0.6345
    DEGRADATION = [0.005, 0.025]
    IMPORT_RANGE = [round((290.9687 + 118.2457) / 100 / 44.5107, 4), round((345.4688 + 247.9368) / 100 / 44.5107, 4)]
    ENGINE_GAIN = 0.018
    CASE = ['sell', 'eff', 'ely_mult', 'disc', 'pv_mult']
    BASE = dict(sell=H.EXPORT_NET, eff=H.EFF_BASE, ely_mult=1.0, disc=H.DISCOUNT[0], pv_mult=1.0)
    ONE_AT_A_TIME = [('sell', H.EXPORT_GROSS), ('eff', H.EFF_HIGH), ('eff', H.EFF_LOW), ('ely_mult', H.ELY_CAPEX_MULT[1]), ('disc', H.DISCOUNT[1]), ('pv_mult', H.PV_CAPEX_MULT[1])]
    COLS = {'Sensitivity/Sellback Rate ($/kWh)': 'sell', 'Sensitivity/Electrolyzer Efficiency (%)': 'eff', 'Sensitivity/Electrolyzer Capital Cost Multiplier (*)': 'ely_mult', 'Sensitivity/NominalDiscountRate (%)': 'disc', 'Sensitivity/PV Capital Cost Multiplier (*)': 'pv_mult', 'Architecture/PV (kW)': 'pv', 'Architecture/Converter (kW)': 'conv', 'Architecture/Electrolyzer (kW)': 'ely', 'Architecture/HTank (kg)': 'tank', 'Architecture/Dispatch': 'dispatch', 'Cost/NPC ($)': 'npc_homer', 'Cost/CAPEX ($)': 'capex', 'System/Elec Cons (kWh/yr)': 'elec_cons', 'PV/Energy Production (kWh/yr)': 'pv_kwh', 'Converter/Inverter Mean Output (kW)': 'inv_kw', 'Grid/Energy Purchased (kWh)': 'buy', 'Grid/Energy Sold (kWh)': 'sold'}
    S2 = pd.read_csv(CS / '03_fuel' / 'data' / 'step2_summary_report.csv').set_index('H2_Vol_Percent')
    NG = S2['Total_NG_Consumption_m3'].rename(index=int)
    H2 = S2['Total_H2_Consumption_kg'].rename(index=int)
    LOAD = pd.read_csv(CS / '04_homer_inputs' / 'data' / 'homer_electric_load.csv').iloc[:, 0].sum()
    CHP_SURPLUS = pd.read_csv(CS / '04_homer_inputs' / 'data' / 'homer_net_grid_sales_gen.csv').iloc[:, 0].sum()

    def pvaf(disc):
        i = disc / 100
        return (1 - (1 + i) ** (-LIFE)) / i

    def is_case(d, **values):
        m = pd.Series(True, index=d.index)
        for k, v in values.items():
            m &= np.isclose(d[k], v)
        return m

    def load_results(r):
        d = pd.read_csv(DATA / f'{r}_sensitivity_all_overall.csv', skiprows=1, low_memory=False)
        d = d[[c for c in COLS if c in d.columns]].rename(columns=COLS)
        for c in ('eff', 'ely_mult'):
            if c not in d:
                d[c] = BASE[c]
        for c in ('pv', 'conv', 'ely', 'tank', 'pv_kwh', 'inv_kw'):
            d[c] = pd.to_numeric(d[c], errors='coerce').fillna(0.0) if c in d else 0.0
        d = d.loc[d.groupby(CASE + ['pv', 'conv', 'ely', 'tank'])['npc_homer'].idxmin()].copy()
        d['ratio'] = r
        return derive(d)

    def derive(d):
        r = d['ratio'].iloc[0]
        f = d['disc'].map(pvaf)
        d['pvaf'] = f
        d['ely_kwh'] = (d['elec_cons'] - d['sold'] - LOAD).clip(lower=0)
        d['ng_m3'] = NG[r]
        d['pv_ac_kwh'] = d['inv_kw'] * 8760
        d['clipped_kwh'] = (d['pv_kwh'] * 0.95 - d['pv_ac_kwh']).clip(lower=0)
        d['unpaid'] = np.minimum(d['sold'], (d['pv_ac_kwh'] - 2 * (LOAD + d['ely_kwh'])).clip(lower=0))
        d['om'] = d['pv'] * H.PV_OM + d['conv'] * H.CONV_OM + d['ely'] * H.ELY_OM + d['tank'] * H.TANK_OM
        d['gas_cost'] = d['ng_m3'] * C_NG
        d['import_cost'] = d['buy'] * C_IMPORT
        d['export_revenue'] = (d['sold'] - d['unpaid']) * d['sell']
        d['opex'] = d['gas_cost'] + d['import_cost'] + d['om'] - d['export_revenue']
        d['npc_total'] = d['npc_homer'] + d['gas_cost'] * f + d['unpaid'] * d['sell'] * f
        d['co2'] = (d['ng_m3'] * F_NG + (d['buy'] - d['sold']) * F_GRID) / 1000
        d['co2_no_credit'] = (d['ng_m3'] * F_NG + d['buy'] * F_GRID) / 1000
        return d

    def optimum(d):
        s = d[(d['pv'] > 0) & (d['tank'] > 0)]
        return s.loc[s['npc_total'].idxmin()] if len(s) else None

    def best(d, mask):
        s = d[mask]
        return s.loc[s['npc_total'].idxmin()] if len(s) else None

    def config(x):
        return f'{x.pv:.0f}/{x.conv:.0f}/{x.ely:.0f}/{x.tank:.0f}'

    def hydrogen_effect(r, opt, ref, ef=F_GRID):
        f = opt['pvaf']
        d_npc = opt['npc_total'] - ref['npc_total']
        d_ng = ref['ng_m3'] - opt['ng_m3']
        d_grid = opt['buy'] - opt['sold'] - (ref['buy'] - ref['sold'])
        d_co2 = (-d_ng * F_NG + d_grid * ef) / 1000
        chain = d_npc + d_ng * C_NG * f
        return dict(d_capex=opt['capex'] - ref['capex'], d_opex=opt['opex'] - ref['opex'], d_npc_total=d_npc, d_co2=d_co2, d_ng_m3=d_ng, d_net_grid_kwh=d_grid, d_co2_no_credit=(-d_ng * F_NG + (opt['buy'] - ref['buy']) * ef) / 1000, ely_from_grid_kwh=opt['buy'] - ref['buy'], ely_from_pv_kwh=ref['sold'] - opt['sold'], lcoh=chain / f / H2[r], gas_value_per_kg=d_ng / H2[r] * C_NG, abatement=d_npc / f / -d_co2 if d_co2 < 0 else np.nan, ef_breakeven=d_ng * F_NG / d_grid if d_grid > 0 else np.nan, gas_price_breakeven=C_NG + d_npc / (d_ng * f), d_npc_without_h2_capital=d_npc - opt['ely'] * H.ELY_CAPEX * opt['ely_mult'] - opt['tank'] * H.TANK_CAPEX, d_sold_paid=opt['sold'] - opt['unpaid'] - (ref['sold'] - ref['unpaid']))

    def read_timeseries(r):
        t = pd.read_csv(DATA / f'{r}_optimum_timeseries.csv', skiprows=[0, 2], low_memory=False)
        if len(t) != 8760:
            raise SystemExit(f'{r}_optimum_timeseries.csv: {len(t)} rows')
        return t

    def degradation_effect(t, opt, rate, ef=F_GRID):
        i = opt['disc'] / 100
        net = (t['Grid Purchases'] - t['Grid Sales']).to_numpy()
        ely = t['Electrolyzer Input'].to_numpy()
        d_npc, d_co2 = (0.0, [])
        for y in range(1, LIFE + 1):
            age = (y - 1) % H.STACK_YEARS + 0.5
            k = 1 / (1 - rate * age)
            new = net + ely * (k - 1)
            d_buy = np.clip(new, 0, None).sum() - np.clip(net, 0, None).sum()
            d_sold = np.clip(-new, 0, None).sum() - np.clip(-net, 0, None).sum()
            d_npc += (d_buy * C_IMPORT - d_sold * opt['sell']) / (1 + i) ** y
            d_co2.append((d_buy - d_sold) * ef / 1000)
        return (d_npc, float(np.mean(d_co2)))

    def electrolyser_operation(t, opt):
        on = t['Electrolyzer Input'].to_numpy() > 1e-06
        starts = int(on[0]) + int((on[1:] & ~on[:-1]).sum())
        flh = t['Electrolyzer Input'].sum() / opt['ely']
        return dict(operating_hours=int(on.sum()), full_load_hours=flh, capacity_factor=flh / 8760, starts=starts, mean_hours_per_start=on.sum() / starts if starts else np.nan, h2_unmet_kg=t['Unmet Hydrogen Load'].sum())

    def main():
        sys.stdout.reconfigure(encoding='utf-8')
        OUT.mkdir(parents=True, exist_ok=True)
        res = {r: load_results(r) for r in RATIOS}
        base = {r: d[is_case(d, **BASE)] for r, d in res.items()}
        grid_only = base[0][(base[0]['pv'] == 0) & (base[0]['conv'] == 0)].iloc[0]
        expect = LOAD * C_IMPORT * grid_only['pvaf']
        assert abs(grid_only['npc_homer'] / expect - 1) < 0.001, (grid_only['npc_homer'], expect)
        assert abs(grid_only['buy'] / LOAD - 1) < 0.001
        ts = {}
        for r in RATIOS[1:]:
            o = optimum(base[r])
            o_h = base[r][(base[r]['pv'] > 0) & (base[r]['tank'] > 0)].sort_values('npc_homer').iloc[0]
            if config(o) != config(o_h):
                print(f'UYARI %{r}: NPC_toplam sıralaması {config(o)}, HOMER NPC sıralaması {config(o_h)}')
            t = ts[r] = read_timeseries(r)
            for col, key in (('Grid Purchases', 'buy'), ('Grid Sales', 'sold'), ('Electrolyzer Input', 'ely_kwh')):
                s = t[col].sum()
                assert abs(s - o[key]) <= max(50, 0.002 * o[key]), (r, col, s, o[key])
        keep = ['ratio', 'pv', 'conv', 'ely', 'tank', 'capex', 'npc_homer', 'npc_total', 'opex', 'gas_cost', 'import_cost', 'om', 'export_revenue', 'co2', 'ng_m3', 'pv_kwh', 'pv_ac_kwh', 'clipped_kwh', 'buy', 'sold', 'unpaid', 'ely_kwh']
        allsys = pd.concat(base.values())[keep].sort_values(['ratio', 'npc_total'])
        allsys.to_csv(OUT / 'step4_all_systems_base.csv', index=False, float_format='%.4f')
        rows = []
        for r in RATIOS:
            d = base[r]
            for pv in H.PV_SPACE:
                for st, m in (('depolu', d['tank'] > 0), ('deposuz', d['tank'] == 0)):
                    if r == 0 and st == 'depolu':
                        continue
                    x = best(d, (d['pv'] == pv) & m)
                    if x is not None:
                        rows.append(dict(ratio=r, pv=pv, storage=st, config=config(x), npc_total=x.npc_total, opex=x.opex, co2=x.co2, unpaid_mwh=x.unpaid / 1000))
        by_pv = pd.DataFrame(rows)
        by_pv.to_csv(OUT / 'step4_best_by_pv.csv', index=False, float_format='%.4f')
        pv_only = base[0][base[0]['pv'] > 0]
        main_rows = [('%0 yalnız şebeke', grid_only)]
        for pv in H.PV_SPACE[1:]:
            main_rows.append((f'%0 şebeke-PV {pv} kW', best(pv_only, pv_only['pv'] == pv)))
        opts = {}
        for r in RATIOS[1:]:
            opts[r] = optimum(base[r])
            main_rows.append((f'%{r} optimum', opts[r]))
        for r in RATIOS[1:]:
            main_rows.append((f'%{r} deposuz en iyi', best(base[r], base[r]['tank'] == 0)))
        main = []
        for name, x in main_rows:
            saving = grid_only.opex - x.opex
            d_capex = x.capex - grid_only.capex
            main.append(dict(system=name, config=config(x), capex=x.capex, opex=x.opex, npc_total=x.npc_total, npv_vs_grid=grid_only.npc_total - x.npc_total, payback_yr=d_capex / saving if saving > 0 and d_capex > 0 else np.nan, co2=x.co2, d_co2_vs_grid=x.co2 - grid_only.co2, co2_no_credit=x.co2_no_credit, d_co2_no_credit_vs_grid=x.co2_no_credit - grid_only.co2_no_credit, unpaid_mwh=x.unpaid / 1000))
        main = pd.DataFrame(main)
        main.to_csv(OUT / 'step4_main_table.csv', index=False, float_format='%.4f')
        CONV_LIFE = 15
        brk = []
        for name, x in main_rows[:2] + main_rows[len(H.PV_SPACE):len(H.PV_SPACE) + len(opts)]:
            f, v = (x.pvaf, 1 / (1 + x.disc / 100))
            stack_years = range(H.STACK_YEARS, LIFE, H.STACK_YEARS)
            left_stack = 1 - (LIFE - max(stack_years)) / H.STACK_YEARS
            left_conv = 1 - (LIFE - CONV_LIFE) / CONV_LIFE
            parts = dict(capital=x.pv * H.PV_CAPEX + x.conv * H.CONV_CAPEX + x.ely * H.ELY_CAPEX + x.tank * H.TANK_CAPEX, replacement=x.ely * H.ELY_REPLACEMENT * sum((v ** y for y in stack_years)) + x.conv * H.CONV_CAPEX * v ** CONV_LIFE, om=x.om * f, grid_purchase=x.buy * C_IMPORT * f, export_revenue=-(x.sold - x.unpaid) * x.sell * f, salvage=-(x.ely * H.ELY_REPLACEMENT * left_stack + x.conv * H.CONV_CAPEX * left_conv) * v ** LIFE, natural_gas=x.gas_cost * f)
            total = sum(parts.values())
            assert abs(total / x.npc_total - 1) < 0.0001, (name, total, x.npc_total)
            brk.append(dict(system=name, config=config(x), **parts, npc_total=total))
        pd.DataFrame(brk).to_csv(OUT / 'step4_npc_breakdown.csv', index=False, float_format='%.2f')

        def ref_for(o, case_df):
            m = (case_df['pv'] == o.pv) & (case_df['conv'] == o.conv)
            return case_df[m].iloc[0]
        hyd = []
        for r in RATIOS[1:]:
            o = opts[r]
            e = hydrogen_effect(r, o, ref_for(o, base[0]))
            e.update(ratio=r, config=config(o), h2_kg=H2[r])
            e.update(electrolyser_operation(ts[r], o))
            hyd.append(e)
        hyd = pd.DataFrame(hyd).set_index('ratio')
        hyd.to_csv(OUT / 'step4_hydrogen_effect.csv', float_format='%.4f')
        tor = []
        for r in RATIOS[1:]:
            e0 = hydrogen_effect(r, opts[r], ref_for(opts[r], base[0]))
            tor.append(dict(ratio=r, parameter='temel', value='', config=config(opts[r]), **e0))
            for key, val in ONE_AT_A_TIME:
                case = dict(BASE, **{key: val})
                o = optimum(res[r][is_case(res[r], **case)])
                ref_case = res[0][is_case(res[0], **{k: case[k] for k in ('sell', 'disc', 'pv_mult')})]
                if o is None:
                    tor.append(dict(ratio=r, parameter=key, value=val, config='uygun sistem yok'))
                    continue
                e = dict(hydrogen_effect(r, o, ref_for(o, ref_case)))
                if key == 'ely_mult' and val != 1:
                    v = 1 / (1 + o.disc / 100)
                    yrs = range(H.STACK_YEARS, LIFE, H.STACK_YEARS)
                    left = 1 - (LIFE - max(yrs)) / H.STACK_YEARS
                    extra = o.ely * H.ELY_CAPEX * (val - 1)
                    add_om = extra * 0.03
                    add_npc = extra * H.STACK_COST_SHARE * (sum((v ** y for y in yrs)) - left * v ** LIFE) + add_om * o.pvaf
                    e['d_npc_total'] += add_npc
                    e['d_opex'] += add_om
                    e['lcoh'] += add_npc / o.pvaf / H2[r]
                tor.append(dict(ratio=r, parameter=key, value=val, config=config(o), **e))
            ref0 = ref_for(opts[r], base[0])
            tor.append(dict(ratio=r, parameter='ef_grid', value=F_GRID_HIGH, config=config(opts[r]), **hydrogen_effect(r, opts[r], ref0, ef=F_GRID_HIGH)))
            for price in IMPORT_RANGE:
                add_npc = (price - C_IMPORT) * e0['ely_from_grid_kwh'] * opts[r]['pvaf']
                e = dict(e0)
                e['d_npc_total'] += add_npc
                e['d_opex'] += (price - C_IMPORT) * e0['ely_from_grid_kwh']
                e['lcoh'] += add_npc / opts[r]['pvaf'] / H2[r]
                tor.append(dict(ratio=r, parameter='import', value=price, config=config(opts[r]), **e))
            for rate in DEGRADATION:
                k_end = 1 / (1 - rate * (H.STACK_YEARS - 0.5))
                month = pd.date_range('2026-01-01', periods=8760, freq='h').month
                need = ts[r]['Electrolyzer Input'].groupby(month).mean().max() * k_end
                o_deg = opts[r]
                if need > o_deg.ely:
                    d = base[r]
                    o_deg = best(d, (d['pv'] > 0) & (d['tank'] > 0) & (d['ely'] >= need))
                e = dict(hydrogen_effect(r, o_deg, ref_for(o_deg, base[0])))
                add_npc, add_co2 = degradation_effect(ts[r], o_deg, rate)
                e['d_npc_total'] += add_npc
                e['d_co2'] += add_co2
                e['lcoh'] += add_npc / o_deg['pvaf'] / H2[r]
                e['abatement'] = e['d_npc_total'] / o_deg['pvaf'] / -e['d_co2'] if e['d_co2'] < 0 else np.nan
                tor.append(dict(ratio=r, parameter='degradation', value=rate, config=config(o_deg), ely_needed_kw=need, **e))
        tor = pd.DataFrame(tor)
        tor.to_csv(OUT / 'step4_sensitivity.csv', index=False, float_format='%.4f')
        eng = []
        for gain in (ENGINE_GAIN, -ENGINE_GAIN):
            cut = gain / (1 + gain)
            for r in RATIOS[1:]:
                o, e = (opts[r], hyd.loc[r])
                ely = e.ely_from_grid_kwh + e.ely_from_pv_kwh
                d_co2 = -cut * (o.ng_m3 * F_NG + ely * F_GRID) / 1000
                d_opex = -cut * (o.ng_m3 * C_NG + e.ely_from_grid_kwh * C_IMPORT + e.ely_from_pv_kwh * o.sell)
                eng.append(dict(ratio=r, gain=gain, fuel_cut=cut, d_co2=d_co2, d_opex=d_opex, h2_effect_co2=e.d_co2, h2_effect_co2_with_gain=e.d_co2 + d_co2, h2_effect_opex=e.d_opex, h2_effect_opex_with_gain=e.d_opex + d_opex))
        eng = pd.DataFrame(eng)
        eng.to_csv(OUT / 'step4_engine_efficiency_bound.csv', index=False, float_format='%.4f')
        sells = np.round(np.arange(0, H.EXPORT_GROSS + 1e-09, 0.0025), 4)
        efs = np.round(np.arange(0, F_GRID_HIGH + 1e-09, 0.01), 4)
        grid_rows = []
        for r in RATIOS[1:]:
            e = hyd.loc[r]
            f = opts[r]['pvaf']
            for s in sells:
                d_npc = e.d_npc_total - (s - H.EXPORT_NET) * e.d_sold_paid * f
                for ef in efs:
                    d_co2 = (-e.d_ng_m3 * F_NG + e.d_net_grid_kwh * ef) / 1000
                    grid_rows.append(dict(ratio=r, sellback=s, ef_grid=ef, d_npc_total=d_npc, d_co2=d_co2, abatement=d_npc / f / -d_co2 if d_co2 < 0 else np.nan))
        grid = pd.DataFrame(grid_rows)
        grid.to_csv(OUT / 'step4_map_sellback_ef.csv', index=False, float_format='%.5f')
        map_figure(grid, hyd)
        report(main, hyd, tor, by_pv)
        figures(main, hyd, tor)
        monthly_figure(grid_only, main_rows[1][1], opts, ts)

    def report(main, hyd, tor, by_pv):
        fmt = lambda v, n=0: '—' if pd.isna(v) else f'{v:,.{n}f}'
        print(f"Yük {LOAD:,.0f} kWh/yıl; satılamayan kojenerasyon fazlası {CHP_SURPLUS:.1f} kWh/yıl; PVAF {pvaf(BASE['disc']):.4f}, CRF {1 / pvaf(BASE['disc']):.5f}\n")
        print('ANA TABLO (temel durum; CO2 satış kredili, yanında kredisiz)')
        print(f"{'Sistem':24s} {'PV/dön/ely/depo':>16s} {'Yatırım $':>10s} {'OPEX $/yıl':>11s} {'NPC_toplam $':>13s} {'NPV $':>10s} {'Geri öd. yıl':>12s} {'CO2 t/yıl':>9s} {'ΔCO2 t':>8s} {'Kredisiz t':>10s} {'Bedelsiz MWh':>12s}")
        for _, x in main.iterrows():
            print(f'{x.system:24s} {x.config:>16s} {fmt(x.capex):>10s} {fmt(x.opex):>11s} {fmt(x.npc_total):>13s} {fmt(x.npv_vs_grid):>10s} {fmt(x.payback_yr, 1):>12s} {fmt(x.co2, 1):>9s} {fmt(x.d_co2_vs_grid, 1):>8s} {fmt(x.co2_no_credit, 1):>10s} {fmt(x.unpaid_mwh, 1):>12s}')
        print('\nHİDROJENİN ETKİSİ (optimum − aynı PV/dönüştürücülü şebeke-PV)')
        for r, e in hyd.iterrows():
            print(f'%{r} {e.config}: ΔYatırım {fmt(e.d_capex)} $, ΔOPEX {fmt(e.d_opex)} $/yıl, ΔNPC {fmt(e.d_npc_total)} $, ΔCO2 {e.d_co2:+.1f} t/yıl (kredisiz {e.d_co2_no_credit:+.1f}) | elektrolizör elektriği şebekeden {fmt(e.ely_from_grid_kwh / 1000, 1)} MWh, satıştan kesilen PV {fmt(e.ely_from_pv_kwh / 1000, 1)} MWh | gaz tasarrufu {fmt(e.d_ng_m3)} m3, ek net şebeke {fmt(e.d_net_grid_kwh / 1000, 1)} MWh | LCOH {e.lcoh:.2f} $/kg (ikame gaz {e.gas_value_per_kg:.2f} $/kg) | azaltım maliyeti {fmt(e.abatement)} $/t | başabaş: EF {fmt(e.ef_breakeven, 3)} kg/kWh, gaz {fmt(e.gas_price_breakeven, 2)} $/m3, H2 yatırımı sıfırken ΔNPC {fmt(e.d_npc_without_h2_capital)} $')
            print(f'     elektrolizör: {e.operating_hours} h çalışma, {e.full_load_hours:,.0f} tam yük saati, KF %{100 * e.capacity_factor:.1f}, {e.starts} kalkış ({e.mean_hours_per_start:.1f} h/kalkış)')
        print('\nDUYARLILIK (hidrojenin etkisi; ΔNPC $ / ΔCO2 t/yıl / LCOH $/kg)')
        for r, g in tor.groupby('ratio'):
            print(f'%{r}:')
            for _, x in g.iterrows():
                print(f'   {x.parameter:12s} {str(x.value):8s} {x.config:>14s}  ΔNPC {fmt(x.d_npc_total):>9s}  ΔCO2 {fmt(x.d_co2, 1):>7s}  LCOH {fmt(x.lcoh, 2):>6s}  azaltım {fmt(x.abatement):>7s}')
        print('\nPV BOYUTUNA GÖRE EN İYİ SİSTEMLER (NPC_toplam $, CO2 t/yıl)')
        print(by_pv.pivot_table(index=['ratio', 'storage'], columns='pv', values='npc_total').round(0).to_string())
        print(by_pv.pivot_table(index=['ratio', 'storage'], columns='pv', values='co2').round(1).to_string())
    FIG_W_IN = 7.0
    TITLE_PT, LABEL_PT, TICK_PT, VALUE_PT = (9.0, 8.5, 7.5, 6.5)
    INK, INK2 = ('black', 'black')
    C_GRID, C_PV, C_H2 = ('#e74c3c', '#16a085', '#5D6D7E')
    C_DOWN, C_UP = ('#16a085', '#e74c3c')
    RAMP = {5: '#A4ADB7', 10: '#808B97', 15: '#5D6D7E', 20: '#2C3E50'}

    def _style(ax):
        ax.tick_params(labelsize=TICK_PT)
        ax.set_axisbelow(True)

    def figures(main, hyd, tor):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch
        plt.rcParams.update({'font.family': 'DejaVu Sans', 'text.color': INK, 'axes.labelcolor': INK2})
        m = main.set_index('system')
        pick = ['%0 yalnız şebeke', f"%0 şebeke-PV {int(hyd.config.iloc[0].split('/')[0])} kW"] + [f'%{r} optimum' for r in hyd.index]
        labels = ['Grid\nonly', 'Grid–\nPV'] + [f'{r}\nvol%' for r in hyd.index]
        colours = [C_GRID, C_PV] + [C_H2] * len(hyd)
        panels = [('opex', 1000.0, '(a) OPEX (10$^3$ \\$/yr)', '{:.0f}'), ('npc_total', 1000000.0, '(b) Total NPC (10$^6$ \\$)', '{:.2f}'), ('co2', 1, '(c) Net CO$_2$ (t/yr)', '{:.0f}')]
        fig, axes = plt.subplots(1, 3, figsize=(FIG_W_IN, 2.75), constrained_layout=True)
        x = np.arange(len(pick))
        for ax, (col, div, title, f) in zip(axes, panels):
            v = m.loc[pick, col].to_numpy() / div
            ax.bar(x, v, 0.68, color=colours)
            ax.axhline(v[0], color=C_GRID, linewidth=0.8, linestyle=(0, (4, 3)), zorder=0)
            for xi, vi in zip(x, v):
                ax.annotate(f.format(vi), (xi, vi), xytext=(0, 1.5), textcoords='offset points', ha='center', va='bottom', fontsize=VALUE_PT, color=INK, bbox=dict(boxstyle='square,pad=0.08', facecolor='white', edgecolor='none'))
            for xi, vi, ci in zip(x[1:], v[1:], colours[1:]):
                dv = vi - v[0]
                ax.text(xi, vi / 2, f"{(f.format(dv) if dv < 0 else '+' + f.format(dv))} ({100 * dv / v[0]:+.1f}%)".replace('-', '−'), rotation=90, ha='center', va='center', fontsize=VALUE_PT - 0.5, color='white', fontweight='bold')
            ax.set_xticks(x)
            ax.set_xticklabels(labels, fontsize=TICK_PT)
            ax.set_ylim(0, v.max() * 1.12)
            ax.set_title(title, fontsize=TITLE_PT, loc='left', color=INK)
            ax.grid(False, axis='x')
            ax.grid(True, axis='y', alpha=0.3)
            _style(ax)
        fig.legend(handles=[Patch(color=C_GRID, label='Grid only'), Patch(color=C_PV, label='Grid–PV'), Patch(color=C_H2, label='Grid–PV with hydrogen')], loc='outside lower center', ncol=3, fontsize=TICK_PT, frameon=False)
        fig.savefig(OUT / 'step4_fig11_comparison.png', dpi=300)
        plt.close(fig)
        names = {'eff': f'Electrolyser efficiency\n{H.EFF_LOW}–{H.EFF_HIGH} %', 'ely_mult': f'Electrolyser capital\n{H.ELY_CAPEX}–{H.ELY_CAPEX * H.ELY_CAPEX_MULT[1]:.0f} \\$/kW', 'degradation': f'Degradation\n0–{100 * DEGRADATION[1]:.1f} %/yr', 'disc': f'Discount rate\n{H.DISCOUNT[1]}–{H.DISCOUNT[0]} %', 'import': f'Import price\n{IMPORT_RANGE[0]}–{IMPORT_RANGE[1]} \\$/kWh', 'sell': f'Export price\n{H.EXPORT_NET}–{H.EXPORT_GROSS} \\$/kWh'}
        order = list(names)[::-1]
        fig = plt.figure(figsize=(FIG_W_IN, 5.5), constrained_layout=True)
        gs = fig.add_gridspec(2, len(hyd), height_ratios=[1, 1.05])
        lo, hi = (tor['lcoh'].min(), tor['lcoh'].max())
        first = None
        for j, r in enumerate(hyd.index):
            ax = fig.add_subplot(gs[0, j], sharey=first)
            first = first or ax
            g = tor[tor.ratio == r]
            b = g[g.parameter == 'temel'].lcoh.iloc[0]
            for i, key in enumerate(order):
                vals = g[g.parameter == key].lcoh.to_numpy()
                down, up = (min(vals.min(), b), max(vals.max(), b))
                ax.barh(i, b - down, left=down, height=0.6, color=C_DOWN)
                ax.barh(i, up - b, left=b, height=0.6, color=C_UP)
                if down < b - 0.005:
                    ax.annotate(f'{down:.1f}', (down, i), xytext=(-2, 0), textcoords='offset points', ha='right', va='center', fontsize=VALUE_PT, color=INK)
                if up > b + 0.005:
                    ax.annotate(f'{up:.1f}', (up, i), xytext=(2, 0), textcoords='offset points', ha='left', va='center', fontsize=VALUE_PT, color=INK)
            ax.axvline(b, color=INK, linewidth=0.8)
            ax.set_xlim(lo - 1.9, hi + 1.9)
            ax.set_yticks(range(len(order)))
            ax.set_yticklabels([names[k] for k in order], fontsize=TICK_PT)
            if j:
                ax.tick_params(axis='y', labelleft=False, length=0)
            ax.set_title(f"({'abcd'[j]}) {r} vol% H$_2$", fontsize=TITLE_PT, loc='left', color=INK)
            ax.set_xlabel(f'LCOH (\\$/kg)\nbase {b:.2f}', fontsize=LABEL_PT)
            ax.grid(False, axis='y')
            ax.grid(True, axis='x', alpha=0.3)
            _style(ax)
        ax = fig.add_subplot(gs[1, :])
        ef = np.linspace(0, 0.7, 141)
        for r, e in hyd.iterrows():
            y = (-e.d_ng_m3 * F_NG + e.d_net_grid_kwh * ef) / 1000
            ax.plot(ef, y, color=RAMP[r], linewidth=2)
            ax.annotate(f'{r} vol%', (ef[-1], y[-1]), xytext=(4, 0), textcoords='offset points', va='center', fontsize=TICK_PT, color=INK)
        ax.axhline(0, color=INK, linewidth=0.8)
        bottom = ax.get_ylim()[0]
        marks = [(hyd.ef_breakeven.mean(), f'break-even\n{hyd.ef_breakeven.mean():.3f}'), (F_GRID, f'grid average\n{F_GRID}'), (F_GRID_HIGH, f'combined margin\n{F_GRID_HIGH}')]
        for xv, text in marks:
            ax.axvline(xv, color=INK2, linewidth=0.8, linestyle=(0, (4, 3)))
            right = xv > 0.4
            ax.annotate(text, (xv, bottom), xytext=(-3 if right else 3, 3), textcoords='offset points', ha='right' if right else 'left', va='bottom', fontsize=VALUE_PT, color=INK2)
        ax.set_xlim(0, 0.7)
        ax.set_xlabel('Grid emission factor (kg CO$_2$/kWh)', fontsize=LABEL_PT)
        ax.set_title('(e) Change in net CO$_2$ caused by hydrogen, relative to the grid–PV system (t/yr)', fontsize=TITLE_PT, loc='left', color=INK)
        ax.grid(True, alpha=0.3)
        _style(ax)
        fig.savefig(OUT / 'step4_fig12_sensitivity.png', dpi=300)
        plt.close(fig)

    def monthly_figure(grid_only, pv_ref, opts, ts):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch
        plt.rcParams.update({'font.family': 'DejaVu Sans', 'text.color': INK, 'axes.labelcolor': INK2})
        days = np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])
        month = np.repeat(np.arange(12), days * 24)
        s2 = pd.read_csv(CS / '03_fuel' / 'data' / 'step2_parametric_results.csv')
        load = pd.read_csv(CS / '04_homer_inputs' / 'data' / 'homer_electric_load.csv').iloc[:, 0].to_numpy()

        def gas(r):
            g = s2.loc[s2['Scenario_H2_Vol'] == r, 'NG_Consumption_m3'].to_numpy()
            assert len(g) == 8760 and abs(g.sum() / NG[r] - 1) < 1e-06, (r, g.sum(), NG[r])
            return g
        assert (opts[5].pv, opts[5].conv) == (pv_ref.pv, pv_ref.conv)
        net = load - ts[5]['Inverter Power Output'].to_numpy()
        buy_pv, sold_pv = (np.clip(net, 0, None), np.clip(-net, 0, None))
        assert abs(buy_pv.sum() / pv_ref.buy - 1) < 0.005 and abs(sold_pv.sum() / pv_ref.sold - 1) < 0.005, (buy_pv.sum(), pv_ref.buy, sold_pv.sum(), pv_ref.sold)
        systems = [('Grid only', grid_only, 0, load, np.zeros(8760)), ('Grid–PV', pv_ref, 0, buy_pv, sold_pv)]
        for r, o in opts.items():
            systems.append((f'{r} vol% H$_2$', o, r, ts[r]['Grid Purchases'].to_numpy(), ts[r]['Grid Sales'].to_numpy()))

        def monthly(v):
            return np.array([v[month == i].sum() for i in range(12)])
        C_GAS, C_IMP, C_OM, C_EXP = ('#5D6D7E', '#e74c3c', '#8E44AD', '#16a085')
        rows = []
        for name, x, r, buy, sold in systems:
            assert x.unpaid < 1.0, (name, x.unpaid)
            g, b, s = (monthly(gas(r)), monthly(buy), monthly(sold))
            cost = [(g * C_NG / 1000.0, C_GAS), (b * C_IMPORT / 1000.0, C_IMP), (np.full(12, x.om / 12 / 1000.0), C_OM), (-s * x.sell / 1000.0, C_EXP)]
            co2 = [(g * F_NG / 1000.0, C_GAS), (b * F_GRID / 1000.0, C_IMP), (-s * F_GRID / 1000.0, C_EXP)]
            assert abs(sum((c.sum() for c, _ in cost)) * 1000.0 / x.opex - 1) < 0.005, (name, x.opex)
            assert abs(sum((c.sum() for c, _ in co2)) / x.co2 - 1) < 0.005, (name, x.co2)
            rows.append((name, x, cost, co2))
        fig, axes = plt.subplots(len(rows), 2, figsize=(FIG_W_IN, 9.3), sharex=True, sharey='col', constrained_layout=True)
        xs = np.arange(12)
        for (name, x, cost, co2), (a, b) in zip(rows, axes):
            for ax, parts, annual, unit in ((a, cost, f'{x.opex / 1000.0:,.1f} thousand \\$/yr', 'OPEX'), (b, co2, f'{x.co2:,.1f} t/yr', 'net CO$_2$')):
                pos, neg = (np.zeros(12), np.zeros(12))
                for v, c in parts:
                    if (v >= 0).all():
                        ax.bar(xs, v, 0.72, bottom=pos, color=c, edgecolor='white', linewidth=0.3)
                        pos += v
                    else:
                        ax.bar(xs, v, 0.72, bottom=neg, color=c, edgecolor='white', linewidth=0.3)
                        neg += v
                total = pos + neg
                for xi, ti, pi in zip(xs, total, pos):
                    ax.annotate(f'{ti:.1f}', (xi, pi), xytext=(0, 1.5), textcoords='offset points', ha='center', va='bottom', fontsize=VALUE_PT - 0.7, color=INK)
                ax.axhline(0, color=INK2, linewidth=0.6)
                ax.set_title(f'{name}: {unit} {annual}', fontsize=TITLE_PT - 1.0, loc='left', color=INK)
                ax.grid(False, axis='x')
                ax.grid(True, axis='y', alpha=0.3)
                _style(ax)
            a.set_ylabel('10$^3$ \\$/month', fontsize=LABEL_PT - 0.5)
            b.set_ylabel('t CO$_2$/month', fontsize=LABEL_PT - 0.5)
        for ax in axes[-1]:
            ax.set_xticks(xs)
            ax.set_xticklabels(list('JFMAMJJASOND'), fontsize=TICK_PT)
        for ax in axes[0]:
            lo, hi = ax.get_ylim()
            ax.set_ylim(lo, hi * 1.12)
        fig.legend(handles=[Patch(color=C_GAS, label='Natural gas'), Patch(color=C_IMP, label='Grid import'), Patch(color=C_OM, label='O&M of the added equipment'), Patch(color=C_EXP, label='Export: revenue (left), CO$_2$ credit (right)')], loc='outside lower center', ncol=2, fontsize=TICK_PT, frameon=False)
        fig.savefig(OUT / 'step4_fig_monthly.png', dpi=300)
        plt.close(fig)

    def map_figure(grid, hyd):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib.colors import LinearSegmentedColormap, LogNorm
        plt.rcParams.update({'font.family': 'DejaVu Sans', 'text.color': INK, 'axes.labelcolor': INK2})
        cmap = LinearSegmentedColormap.from_list('green', ['#e8f6f3', C_PV, '#0b5345'])
        levels = [1500, 2000, 3000, 5000, 10000]
        ef_max = 0.14
        fig, axes = plt.subplots(1, len(hyd), figsize=(FIG_W_IN, 2.6), sharey=True, constrained_layout=True)
        for j, (ax, r) in enumerate(zip(axes, hyd.index)):
            g = grid[grid.ratio == r]
            npc = g[g.ef_grid == 0].set_index('sellback').d_npc_total
            co2 = g[g.sellback == 0].set_index('ef_grid').d_co2
            first = g[(g.ef_grid == 0) & (g.sellback == 0)].iloc[0]
            f = first.d_npc_total / (first.abatement * -first.d_co2)
            slope = (co2.iloc[1] - co2.iloc[0]) / (co2.index[1] - co2.index[0])
            y = npc.index.to_numpy()
            x = np.linspace(0, -co2.iloc[0] / slope * 0.9995, 400)
            keep = slice(None)
            zz = npc.to_numpy()[:, None] / f / -(co2.iloc[0] + slope * x[None, :])
            check = g[(g.ef_grid == 0.05) & (g.sellback == y[10])].abatement.iloc[0]
            assert abs(np.interp(0.05, x, zz[10]) / check - 1) < 0.001
            ax.axvspan(hyd.ef_breakeven.mean(), ef_max, color='#d9dde1', zorder=0)
            ax.contourf(x[keep], y, zz, levels=[800] + levels + [40000], cmap=cmap, norm=LogNorm(800, 40000), extend='max')
            cs = ax.contour(x[keep], y, zz, levels=levels, colors='black', linewidths=0.5)
            ax.clabel(cs, fmt=lambda v: f'{v:,.0f}', fontsize=VALUE_PT - 0.5, inline_spacing=2, manual=[(np.interp(lv, zz[len(y) // 2], x), y[len(y) // 2]) for lv in levels])
            ax.axvline(hyd.ef_breakeven.mean(), color=INK, linewidth=0.8, linestyle=(0, (4, 3)))
            ax.axhline(H.EXPORT_NET, color=C_GRID, linewidth=0.8, linestyle=(0, (4, 3)))
            ax.text(hyd.ef_breakeven.mean() + 0.004, y.max() / 2, 'hydrogen raises\nnet CO$_2$', rotation=90, ha='left', va='center', fontsize=VALUE_PT, color=INK)
            ax.set_xlim(0, ef_max)
            ax.set_ylim(0, y.max())
            ax.set_xticks([0, 0.05, 0.1])
            ax.set_title(f"({'abcd'[j]}) {r} vol% H$_2$", fontsize=TITLE_PT, loc='left', color=INK)
            ax.set_xlabel('Grid emission factor\n(kg CO$_2$/kWh)', fontsize=LABEL_PT)
            ax.grid(False)
            _style(ax)
        axes[0].set_ylabel('Export price (\\$/kWh)', fontsize=LABEL_PT)
        fig.savefig(OUT / 'step4_fig_map.png', dpi=300)
        plt.close(fig)
    if __name__ == '__main__':
        main()
    return SimpleNamespace(**locals())


# --------------------------------------------------------------------------------------------------
# Order of the analysis
# --------------------------------------------------------------------------------------------------
STAGES = [
    ('1.1 Building energy simulation', building_simulation, True),
    ('1.2 Weather resources', weather_resources, False),
    ('1.3 Figure: site climate', site_climate_figure, False),
    ('1.4 Figures: demand', demand_figures, False),
    ('1.5 Figure: methodology', methodology_flowchart, False),
    ('1.6 Figure: system diagram', system_diagram, False),
    ('2.1 Trigeneration plant', plant_simulation, False),
    ('2.3 Figure: energy supplied by the plant', supplied_figure, False),
    ('2.4 Figure: load left to the grid', unmet_figure, False),
    ('3.1 Natural gas and hydrogen by blending ratio', fuel_split, False),
    ('3.2 Figures: fuel consumption', fuel_figures, False),
    ('4.1 Load series for HOMER Pro', homer_loads, False),
    ('5.2 HOMER Pro model files', homer_model_files, True),
    ('6.1 Costs, emissions and the effect of hydrogen', evaluation, False),
]


def main():
    everything = "--all" in sys.argv
    sys.argv = sys.argv[:1]
    for title, stage, external in STAGES:
        if external and not everything:
            print(f"-- skipped (its output is included): {title}")
            continue
        print(f"== {title}")
        stage()
    print("done")


if __name__ == "__main__":
    main()
