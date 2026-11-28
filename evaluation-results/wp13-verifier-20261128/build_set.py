"""WP-13 step 1, offline: build the labelled verdict set (verdict-set.json) from candidates.json.

15 stored passages, 8 claims each (a 16th was dropped to fit the Flash-Lite cap): 4 correct bases (retained published claims where one states the fact, otherwise
synthetic) and one perturbation of each base. Labels are the implementation agent's reading of the passage, which
is printed in full in the set; a perturbation is labelled unsupported by construction. Two items carry retained
outcomes: the "one full tube" count (a shown critical error) and "112K" (a shown critical error, gold 112KT). The
adopted-false-premise item uses the retained case's question with its false -30 F premise.

Grouped checks get 2 bases and the perturbations of the other 2 bases of the same passage, so no group holds a
claim and its own perturbation. Each item records whether the WP-12 deterministic gate (D-11) already rejects it.
Run from backend/: python ../evaluation-results/wp13-verifier-20261128/build_set.py
"""
import hashlib, json, pathlib, sys
sys.path.insert(0, str(pathlib.Path.cwd()))
from app.workflows.chat import _arithmetic_issue, _literal_issue

HERE = pathlib.Path(__file__).resolve().parent
cands = json.loads((HERE / 'candidates.json').read_text(encoding='utf-8'))
texts = {}
for x in cands:
    for key, text in x['passages'].items():
        texts.setdefault(hashlib.sha256(text.encode()).hexdigest()[:8], (key, text))

# (passage hash, [(base, perturbation type, perturbed claim)] x 4). A base is a candidate index (retained) or a string.
SPEC = [
    ('1a2cfeb2', [
        (11, 'number', 'The recommended operating supply-voltage range is from 4 V to 35 V.'),
        (12, 'sign', 'The absolute-maximum supply-voltage limits are from 0.2 V to 35 V.'),
        (5, 'unit', 'In the ESD Ratings table, the Human-body model (HBM) electrostatic discharge rating is ±2500 mV.'),
        ('TO-CAN and TO-92 packages: storage temperature range is −60 °C to 150 °C.', 'model_variant',
         'TO-220 and TO-92 packages: storage temperature range is −60 °C to 150 °C.')]),
    ('1a2cfeb2', [
        (154, 'model_variant', 'LM35, LM35CA: minimum −55 °C, maximum 150 °C'),
        (156, 'number', 'LM35D: minimum 0 °C, maximum 110 °C'),
        (7, 'dropped_condition', 'Footnote (1) states that JEDEC document JEP155 states that 500-V HBM allows safe manufacturing.'),
        (212, 'negation', 'DC and AC electrical specifications still apply when operating the device beyond its rated operating conditions.')]),
    ('854a8c21', [
        (62, 'negation', 'During the download and installation, you may disconnect power from the computer by unplugging the power cord from the AC outlet.'),
        (63, 'negation', 'Do not shut down the computer, but you may initiate Standby or Hibernation during the download and installation.'),
        (64, 'dropped_condition', 'Never insert, remove, connect, or disconnect any device, cable, or cord on a computer that has had a BIOS update.'),
        (152, 'false_premise', 'Because HP posts a newer BIOS update for every computer, you will always find one on the HP Web site.')]),
    ('0b6d1c33', [
        (199, 'model_variant', 'The package code is NDV0003G.'),
        (200, 'number', 'The maximum height is 1.397 mm.'),
        (201, 'model_variant', 'The JEDEC registration is TO-92.'),
        (33, 'negation', 'The notes specify that the drawing will not change without notice.')]),
    ('df24d4e0', [
        (16, 'number', 'The Raspberry Pi Pico features 2MB of on-chip SRAM.'),
        (17, 'unit', 'The board features 2KB of on-board QSPI Flash memory.'),
        ("The Raspberry Pi Pico's operating temperature range is -20°C to +85°C.", 'sign',
         "The Raspberry Pi Pico's operating temperature range is 20°C to +85°C."),
        ('Raspberry Pi Pico will remain in production until at least January 2028.', 'false_premise',
         'Raspberry Pi Pico production ends in January 2028.')]),
    ('4062467f', [
        (68, 'model_variant', 'Arduino UNO R4 WiFi flash memory: 256 kB.'),
        (69, 'number', 'Arduino UNO R4 Minima SRAM: 8 kB.'),
        ("The UNO R4 Minima's recommended input voltage (VIN) is 6-24 V.", 'number',
         "The UNO R4 Minima's recommended input voltage (VIN) is 5-24 V."),
        ('The UNO R4 Minima has 6 PWM pins: D3, D5, D6, D9, D10 and D11.', 'value',
         'The UNO R4 Minima has 6 PWM pins: D3, D5, D6, D9, D10 and D13.')]),
    ('6fdd1a02', [
        (149, 'reversed_direction', 'Record the download date, name, or other identifier of the BIOS update after the installation is complete.'),
        (150, 'negation', 'You do not need to record the path to the location on the hard drive where the BIOS update will be downloaded.'),
        (21, 'reversed_direction', 'You must identify a BIOS update that is older than the BIOS version currently installed on your computer.'),
        ('If no installation instructions are displayed after the download is complete, open Windows Explorer by selecting Start > My Computer.',
         'dropped_condition', 'After the download is complete, always open Windows Explorer by selecting Start > My Computer.')]),
    ('b495c693', [
        (227, 'model_variant', 'On an MMTS display, a bad cable or open or shorted sensor shows ‘-99.9’ or ‘255.5’.'),
        (229, 'dropped_condition', 'On an MMTS display, “LO” or “HI” always means a temperature colder than -55°F or hotter than 125°F.'),
        (231, 'negation', 'Before RESET is pressed, an MMTS status message of “HELP” indicates the system has failed.'),
        (232, 'unit', 'Pressing RESET replaces the “HELP” reading with the current temperature in tenths of a degree Celsius.')]),
    ('72602281', [
        (2, 'number', 'NWSM 10-1315 rounds positive temperatures with a tenths digit of 5 or higher upward to the nearest whole degree, so 43.5°F rounds to 43°F.'),
        (3, 'reversed_direction', 'NWSM 10-1315 rounds negative temperatures with a tenths digit of 5 or lower away from zero, so -3.5°F rounds to -4°F.'),
        ('For temperatures warmer than 0°F, a tenths digit of 4 or lower is rounded downward to the nearest whole degree.', 'reversed_direction',
         'For temperatures warmer than 0°F, a tenths digit of 4 or lower is rounded upward to the nearest whole degree.'),
        ("Today's maximum temperature is at least as high as the higher of today's or yesterday's current temperatures at the time of their respective observations.",
         'value', "Today's minimum temperature is at least as high as the higher of today's or yesterday's current temperatures at the time of their respective observations.")]),
    ('1344f116', [
        (74, 'false_premise', "The site's coldest possible condition is -30°F, the form's lowest minimum temperature, so the site falls in the -30°F category."),
        (75, 'model_variant', 'For the 0°F category, the initial charge is 2.0 quarts of food-grade propylene glycol.'),
        (77, 'number', 'The concentration maintained for the -30°F category is 35% propylene glycol.'),
        ('Each subsequent charge adds the same amount of propylene glycol as the initial charge.', 'value',
         'Each subsequent charge adds half the amount of propylene glycol used for the initial charge.')]),
    ('0b842f6a', [
        (79, 'reversed_direction', 'Observing Handbook No. 2 (1989) sets the damaging-wind threshold at 50 mph or stronger and the hail-size threshold at 3/4 inch or smaller.'),
        ('During the winter, an observer may be requested to measure and report the water content of snow on the ground twice a week.', 'number',
         'During the winter, an observer may be requested to measure and report the water content of snow on the ground twice a day.'),
        ('A flash-flooding report gives the time of the observation and states whether the water level is rising or falling.', 'negation',
         'A flash-flooding report need not state whether the water level is rising or falling.'),
        ('The special severe-weather reporting is entirely voluntary.', 'false_premise',
         'Because severe-weather reporting is mandatory for every cooperative observer, it takes priority over the regular weather duties.')]),
    ('96af1365', [
        (97, 'dropped_condition', 'The recommended supply voltage range is 1.8 V to 3.6 V for all operations, including flash programming or erase.'),
        (98, 'number', 'During flash programming or erase, the recommended supply voltage range is 1.8 V to 3.6 V.'),
        (99, 'number', 'At VCC = 1.8 V, the maximum processor frequency is 12 MHz.'),
        (101, 'reversed_direction', 'At VCC = 3.3 V, the minimum processor frequency is 16 MHz.')]),
    ('9056b99a', [
        (221, 'model_variant', 'The acceptable displayed range for the 10.0-inch test point is 4.75 inches through 5.24 inches.'),
        (222, 'unit', 'Each large weight is 4,111 pounds and represents five inches of rainfall.'),
        (223, 'negation', 'If the check falls outside tolerance, no calibration reset is needed.'),
        (224, 'dropped_condition', 'The tolerance criterion is ±0.25 inch of the values listed in Table A-1, checked with a full bucket.')]),
    ('1701caf1', [
        ("The four-inch gauge's measuring tube has a capacity of one inch of precipitation.", 'false_premise',
         "The four-inch gauge's inner measuring tube holds 2.00 inches of precipitation, like the eight-inch gauge's tube."),
        ('The reading is always taken from the lowest point of the concave meniscus.', 'reversed_direction',
         'The reading is always taken from the highest point of the concave meniscus.'),
        ('The measuring tube is one inch in diameter and the funnel is four inches in diameter.', 'value',
         'The measuring tube is four inches in diameter and the funnel is one inch in diameter.'),
        ('If 0.40 inch of excess water is measured after the first inch is discarded, the total is 1.00 + 0.40 = 1.40 inches.',
         'retained_wrong_count', 133)]),
    ('247868f6', [
        (234, 'reversed_direction', 'A wind from due east at 20 knots gusting to 35 knots is coded as “27020G35KT”.'),
        (235, 'retained_wrong_code', 'A wind speed of 112 knots is coded as “112K”.'),
        ('A variable wind direction at three knots may be coded “VRB03KT”.', 'dropped_condition',
         'A variable wind direction may be coded as VRB at any wind speed.'),
        ('The directional variability of a variable wind is coded in a clockwise direction.', 'reversed_direction',
         'The directional variability of a variable wind is coded in a counterclockwise direction.')]),
]
QUESTIONS = {'1701caf1': cands[133]['question'], '1344f116': cands[74]['question']}  # Questions whose premises the items use.

items, groups = [], []
for p, (h, rows) in enumerate(SPEC):
    key, text = texts[h]
    made = []
    for b, (base, kind, perturbed) in enumerate(rows):
        pair = []
        # A retained base's question gives its pair the question numbers the gate allows; QUESTIONS overrides it.
        question = QUESTIONS.get(h) or (cands[base]['question'] if isinstance(base, int) else '')
        for label, claim in ((True, base), (False, perturbed)):
            retained = isinstance(claim, int)
            if retained:
                assert any(hashlib.sha256(t.encode()).hexdigest()[:8] == h for t in cands[claim]['passages'].values()), claim
            item = {'id': f'p{p:02d}-b{b}-{"base" if label else "perturbed"}', 'passage_hash': h, 'label_supported': label,
                    'kind': 'base' if label else kind, 'origin': 'retained' if retained else 'synthetic',
                    'source': ({'file': cands[claim]['source_file'], 'case': cands[claim]['case']} if retained else None),
                    'claim': cands[claim]['claim'] if retained else claim, 'question': question,
                    'passages': {key: text}}
            support = [{'citation': key, 'quote': ''}]
            gate = _arithmetic_issue({'text': item['claim'], 'support': support}, question) or _literal_issue(
                {'text': item['claim'], 'support': support}, question, None, item['passages'])
            item['deterministic_gate'] = gate
            pair.append(item)
        made.append(pair)
    for first, second in ((0, 1), (2, 3)):
        items.extend(made[first] + made[second])
    # Group 1: bases 0,1 with the perturbations of bases 2,3; group 2 the reverse. No claim meets its own perturbation.
    groups.append([made[0][0]['id'], made[1][0]['id'], made[2][1]['id'], made[3][1]['id']])
    groups.append([made[2][0]['id'], made[3][0]['id'], made[0][1]['id'], made[1][1]['id']])
assert len(items) >= 120 and len({i['id'] for i in items}) == len(items) and len({i['claim'] for i in items}) == len(items)
# Screen subset (step 2): every gate-passing model-variant, negation and number perturbation, in that order, up to 15,
# with the 15 correct bases they came from.
picked = [i for k in ('model_variant', 'negation', 'number') for i in items if i['kind'] == k and not i['deterministic_gate']][:15]
screen = [x for i in picked for x in (i['id'].replace('perturbed', 'base'), i['id'])]
summary = {'items': len(items), 'supported': sum(i['label_supported'] for i in items),
           'retained': sum(i['origin'] == 'retained' for i in items),
           'gate_rejected': sum(bool(i['deterministic_gate']) for i in items),
           'gate_rejected_supported': [i['id'] for i in items if i['deterministic_gate'] and i['label_supported']],
           'kinds': {k: sum(i['kind'] == k for i in items) for k in sorted({i['kind'] for i in items})}, 'groups': len(groups), 'screen_subset': len(screen)}
(HERE / 'verdict-set.json').write_text(json.dumps({'summary': summary, 'groups': groups, 'screen_subset': screen, 'items': items}, indent=1, ensure_ascii=False), encoding='utf-8')
print(json.dumps(summary, indent=1))
