# Demo: Merging Duplicate Patient Records

You do every step yourself in the browser with one admin account. It takes about 5 minutes on camera.

**The story:** Robert Hollister came in for a first visit. At his second visit he gave his nickname, "Bob," and a second chart was made for him. His history is now split across two charts, and an admin merges them back into one.

## Before you record

1. Start the app:
   ```
   venv\Scripts\python.exe -m uvicorn main:app --reload
   ```
2. You need an admin account. If you don't have one yet, run `venv\Scripts\python.exe create_admin.py`.
3. Open http://127.0.0.1:8000/login and log in as your admin.
4. Keep a notepad open to write down two MRNs.

## Part 1: Create the first chart (Robert)

1. Click **Chart** at the top of the page.
2. Click **New patient** and enter:
   - Last name: `Hollister`
   - First name: `Robert`
   - Date of birth: `04/17/1958`
   - Sex: `Male`
3. Click **Create patient**. Robert's chart opens. **Write down his MRN** from the banner at the top. This is the **Keep MRN**.
4. Under **Vital signs**, click the **Normal adult** example button, then **Check vitals**, then **File vitals**.

## Part 2: Create the duplicate (Bob)

1. Click **New patient** again and enter:
   - Last name: `Hollister`
   - First name: `Bob`
   - Date of birth: `04/17/1958`
   - Sex: `Male`
2. Click **Create patient**. A **Possible existing patient** warning appears and lists Robert because of the *same date of birth* and *same sex*.
   > Say: "The system warns that this could be the same person. A busy clinician might click past it anyway."
3. Click **None of these. Create a new patient**. Bob's chart opens. **Write down his MRN.** This is the **Duplicate MRN**.
4. Under **Vital signs**, click **Hypertensive crisis**, then **Check vitals** (the critical alerts appear), then **File vitals**.
5. Search `Hollister` in **Find a patient**. Two charts come up.
   > Say: "Anyone who opens Robert's chart can't see this critical blood pressure. It's filed on Bob's chart."

## Part 3: Merge the charts

1. Click **Admin** at the top of the page, then the **Patients** tab.
2. In **All patients**, both Hollister records are listed as *Active*.
3. In **Merge duplicate patients**, enter:
   - Keep MRN: *Robert's MRN*
   - Duplicate MRN: *Bob's MRN*
   - Reason: `Same person: nickname Bob given at second visit; same DOB and sex.`
4. Click **Merge records**. The confirmation box shows both names, birth dates, and reading counts. Click **OK**.
5. The notice reads *"Merged. 6 reading(s) moved to MRN …"*.
6. Point out:
   - **All patients:** Bob's record is still listed, now marked *Merged into* Robert's MRN. Nothing was deleted.
   - **Merge history:** the time, both MRNs, readings moved, who merged them, and the reason.

## Part 4: Show the result

1. Click **Chart** and search `Hollister`. Only **Robert** comes up now.
2. Open Robert's chart. **Reading history** has both visits (12 readings), and the **Trends** charts include the crisis readings.
3. Search **Bob's MRN**. Robert's chart opens with the message *"MRN … was merged into this record."*
   > Say: "An old MRN on a wristband or a printout still finds the right patient."

## Points to say on camera

- A merge moves the readings and hides the duplicate. Nothing is deleted.
- Only admins can merge, a reason is required, and every merge is logged permanently.
- Old MRNs keep working.

## If you need another take

A record can't be merged twice, and the Hollister charts stay in the database. For each new take, use a new last name with the same steps, for example `Whitfield`, `Calloway`, or `Brandt`.
