"""Insert only missing demo records. Each date gets its own visit and queue keys."""
from datetime import date, time

from django.db import transaction

from .models import Customer, Schedule, Technician, TimeSlot, Visit, WaitingEntry

TECHNICIANS = {"T1": "Amit Rao", "T2": "Meera Shah", "T3": "Rohan Das"}
HOURS = (9, 11, 14, 16)

# Fictional customer, language, appliance, problem, technician code, start hour.
BOOKINGS = [
    ("Asha Nair", "English", "AC", "Not cooling", "T1", 9),
    ("Kabir Jain", "Hindi", "Refrigerator", "Ice buildup", "T1", 11),
    ("Neha Roy", "Bengali", "Washing machine", "Drum stuck", "T1", 14),
    ("Vivek Sen", "English", "Microwave", "Timer faulty", "T1", 16),
    ("Diya Patel", "Gujarati", "Refrigerator", "Door seal loose", "T2", 9),
    ("Arjun Iyer", "Tamil", "AC", "Water dripping", "T2", 11),
    ("Pooja Kale", "Marathi", "Microwave", "Plate stuck", "T2", 14),
    ("Ishaan Verma", "Hindi", "Washing machine", "Drain blocked", "T3", 9),
    ("Tara Bose", "Bengali", "Microwave", "Display blank", "T3", 11),
    ("Nikhil Menon", "English", "AC", "Fan rattling", "T3", 16),
]

# All four prefer fully reserved morning slots.
QUEUE = [
    ("Riya Joshi", "Hindi", "AC", 9),
    ("Dev Soni", "Gujarati", "Refrigerator", 11),
    ("Lata Rao", "English", "Microwave", 9),
    ("Sahil Ali", "Hindi", "Washing machine", 11),
]


def get_customer(number, name, language):
    customer, _ = Customer.objects.get_or_create(
        phone_identifier=f"MOCK-CUSTOMER-{number:02}",
        defaults={"name": name, "preferred_language": language,
                  "address": f"Flat {number}, Sample Gardens, Mock Nagar"},
    )
    return customer


@transaction.atomic
def seed_postgres(day: date) -> int:
    techs = {code: Technician.objects.get_or_create(code=code, defaults={"name": name})[0]
             for code, name in TECHNICIANS.items()}
    slots = {hour: TimeSlot.objects.get_or_create(
        start_time=time(hour), defaults={"end_time": time(hour + 2)},
    )[0] for hour in HOURS}

    visit_ids = []
    for number, (name, language, appliance, issue, code, hour) in enumerate(BOOKINGS, 1):
        key = f"demo-{day}-{number}"
        visit = Visit.objects.filter(seed_key=key).first()
        if visit is None:
            visit = Visit.objects.create(
                seed_key=key, customer=get_customer(number, name, language), appliance_type=appliance,
                original_visit_date=day, current_visit_date=day,
                problem_description=issue, landmark=f"Mock gate {number}", preferred_slot=slots[hour],
            )
            Schedule.objects.create(
                visit=visit, technician=techs[code], slot=slots[hour],
                scheduled_date=day, decision_reason="Initial demo reservation",
            )
        visit_ids.append(visit.id)

    for number, (name, language, appliance, hour) in enumerate(QUEUE, 11):
        key = f"demo-{day}-{number}"
        if not WaitingEntry.objects.filter(seed_key=key).exists():
            WaitingEntry.objects.create(
                seed_key=key, customer=get_customer(number, name, language), appliance_type=appliance,
                requested_date=day, preferred_slot=slots[hour],
            )
    return visit_ids[0]
