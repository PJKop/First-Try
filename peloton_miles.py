#!/usr/bin/env python3
"""
Peloton Miles Tracker
Fetches your total cycling miles for the current year and shows progress toward 1650 miles.
"""

import os
import sys
import time
import datetime
import requests
import boto3
from botocore.exceptions import BotoCoreError, ClientError

BASE_URL = "https://api.onepeloton.com"
GOAL_MILES = 1650


def login(username: str, password: str) -> tuple[str, str]:
    """Authenticate with Peloton and return (user_id, session cookie string)."""
    session = requests.Session()
    resp = session.post(
        f"{BASE_URL}/auth/login",
        json={"username_or_email": username, "password": password},
        headers={"Content-Type": "application/json"},
        timeout=30,
    )
    if resp.status_code == 401:
        print("Error: Invalid Peloton credentials. Check PELOTON_USERNAME and PELOTON_PASSWORD.")
        sys.exit(1)
    resp.raise_for_status()
    data = resp.json()
    user_id = data["user_id"]
    return user_id, session


def get_workouts_this_year(session: requests.Session, user_id: str) -> list[dict]:
    """Fetch all cycling workouts completed this year."""
    year = datetime.date.today().year
    start_of_year = int(datetime.datetime(year, 1, 1).timestamp())

    workouts = []
    page = 0
    page_size = 100

    while True:
        resp = session.get(
            f"{BASE_URL}/api/user/{user_id}/workouts",
            params={
                "limit": page_size,
                "page": page,
                "joins": "ride",
                "sort_by": "-created_at",
            },
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()

        batch = data.get("data", [])
        if not batch:
            break

        for workout in batch:
            created_at = workout.get("created_at", 0)
            # Stop paginating once we're past this year
            if created_at < start_of_year:
                return workouts
            discipline = workout.get("fitness_discipline", "")
            if discipline == "cycling":
                workouts.append(workout)

        total_pages = data.get("page_count", 1)
        page += 1
        if page >= total_pages:
            break

        time.sleep(0.2)  # be polite to the API

    return workouts


def get_workout_distance(session: requests.Session, workout: dict) -> float:
    """
    Return the distance in miles for a workout.
    The top-level workout object includes a 'distance' field for cycling.
    """
    # The workouts list endpoint includes distance directly on cycling workouts
    distance = workout.get("distance")
    if distance is not None:
        return float(distance)

    # Fallback: fetch the full workout summary
    workout_id = workout.get("id")
    if not workout_id:
        return 0.0
    try:
        resp = session.get(
            f"{BASE_URL}/api/workout/{workout_id}/performance_graph",
            params={"every_n": 5},
            timeout=30,
        )
        if resp.ok:
            data = resp.json()
            summaries = data.get("summaries", [])
            for s in summaries:
                if s.get("slug") == "distance":
                    return float(s.get("value", 0))
    except Exception:
        pass
    return 0.0


def send_sms(phone: str, message: str) -> None:
    """Send message to phone number via AWS SNS. Phone must be in E.164 format (+15551234567)."""
    try:
        sns = boto3.client("sns")
        sns.publish(PhoneNumber=phone, Message=message)
        print(f"Text sent to {phone}.")
    except (BotoCoreError, ClientError) as e:
        print(f"Warning: failed to send SMS — {e}")


def render_progress_bar(current: float, goal: float, width: int = 40) -> str:
    pct = min(current / goal, 1.0)
    filled = int(pct * width)
    bar = "#" * filled + "-" * (width - filled)
    return f"[{bar}] {pct * 100:.1f}%"


def build_sms(total_miles: float, remaining: float, days_left: int, today: datetime.date) -> str:
    pct = min(total_miles / GOAL_MILES * 100, 100.0)
    lines = [
        f"Peloton update ({today.strftime('%b %d, %Y')})",
        f"Miles biked: {total_miles:.1f} / {GOAL_MILES} ({pct:.1f}%)",
        f"Miles left:  {remaining:.1f}",
    ]
    if remaining == 0:
        lines.append("You hit your 1650-mile goal!")
    elif days_left > 0:
        lines.append(f"Days left in {today.year}: {days_left}")
        lines.append(f"Pace needed: {remaining / days_left:.1f} mi/day")
    return "\n".join(lines)


def main():
    username = os.environ.get("PELOTON_USERNAME")
    password = os.environ.get("PELOTON_PASSWORD")
    phone = os.environ.get("PELOTON_PHONE")  # E.164 format, e.g. +15551234567

    if not username or not password:
        print("Error: Set PELOTON_USERNAME and PELOTON_PASSWORD environment variables.")
        print("  export PELOTON_USERNAME='your@email.com'")
        print("  export PELOTON_PASSWORD='yourpassword'")
        sys.exit(1)

    print("Connecting to Peloton...")
    user_id, session = login(username, password)
    print(f"Logged in. Fetching {datetime.date.today().year} cycling workouts...")

    workouts = get_workouts_this_year(session, user_id)
    print(f"Found {len(workouts)} cycling workout(s) this year.")

    total_miles = 0.0
    for w in workouts:
        total_miles += get_workout_distance(session, w)

    remaining = max(GOAL_MILES - total_miles, 0.0)
    today = datetime.date.today()
    day_of_year = today.timetuple().tm_yday
    days_left = 365 - day_of_year

    print()
    print("=" * 52)
    print(f"  Peloton Miles Tracker — {today.year}")
    print("=" * 52)
    print(f"  Miles biked so far : {total_miles:>8.1f}")
    print(f"  Goal               : {GOAL_MILES:>8}")
    print(f"  Miles remaining    : {remaining:>8.1f}")
    print()
    print(f"  {render_progress_bar(total_miles, GOAL_MILES)}")
    print()
    if remaining == 0:
        print("  Congratulations! You've hit your 1650-mile goal!")
    else:
        if days_left > 0:
            daily_needed = remaining / days_left
            print(f"  Days left in {today.year}  : {days_left:>8}")
            print(f"  Miles/day needed   : {daily_needed:>8.1f}")
    print("=" * 52)

    if phone:
        sms = build_sms(total_miles, remaining, days_left, today)
        send_sms(phone, sms)
    else:
        print("\nTip: set PELOTON_PHONE=+15551234567 to also receive a text summary.")


if __name__ == "__main__":
    main()
