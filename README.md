# FusionFoil

![FusionFoil logo](Source/airfoil/resources/32x32@2x.png)

FusionFoil is an Autodesk Fusion add-in that creates airfoil splines from two sketch points. Choose a section from the UIUC Airfoil Coordinates Database, open a local `.dat` file, or enter a custom NACA 4-digit code. The add-in can refresh airfoils after parameter changes and when you run **Compute All**.

## Airfoil database

[Database](Database) contains all 1,674 unchanged coordinate files from Michael Selig’s December 14, 2026 UIUC release. FusionFoil reads these files offline. The picker offers 1,672 profiles, including the individual 30P-30N slat, main element, and flap. The combined 30P-30N assembly and single-surface NACA-1 cowl are outside the picker’s single closed spline model. [UIUC Airfoil Coordinates Database](https://m-selig.ae.illinois.edu/ads/coord_database.html) · [Official archive](https://m-selig.ae.illinois.edu/ads/archives/coord_seligFmt.zip)

## Install the add-in

1. In Fusion, open **Utilities → Scripts and Add-Ins** and choose **+ → Script or add-in from device**.
2. Select the `FusionFoil` repository folder containing [FusionFoil.py](FusionFoil.py), [FusionFoil.manifest](FusionFoil.manifest), `Source`, and `Database`.
3. FusionFoil is set to load automatically when Fusion opens. To use it immediately, select **FusionFoil** on the **Add-Ins** tab and click **Run**. For an existing installation, check that **Run on Startup** is enabled.

To run FusionFoil as a one-off script, create a Python script named `FusionFoil`, copy in [FusionFoil.py](FusionFoil.py), [Source](Source), and [Database](Database), and keep Fusion's generated script manifest. Start the script while editing a sketch. Automatic updates and **Compute All** integration require the add-in.

## Create and update an airfoil

1. Edit a sketch with two distinct points marking the leading and trailing edges. The endpoints of a dimensioned construction line work well.
2. Click **FusionFoil** on the Sketch toolbar. You can also open it from **Sketch → Create → FusionFoil**. Select the chord points and set the fit point count. Use **Find airfoil** to search the database, click **Open .dat File…** to select a local profile, or clear the search to choose **Custom NACA 4-digit** and enter a code or unitless Fusion expression.
3. Enable **Auto-update** to refresh the airfoil after its inputs change and Fusion returns to Select. While you edit a sketch, automatic refresh is limited to that sketch.
4. With the add-in running, run **Compute All** to check the airfoils in the active design, including those with **Auto-update** disabled. Finish any active sketch edit first to refresh the entire design in one pass.

Enable **Fixed spline** in **Create** or **Update** mode to lock the spline in the sketch. In **Update** mode, the checkbox reflects the selected spline's current state. **Auto-update** and **Compute All** temporarily unfix a fixed spline when its shape needs to change and fix it again afterward.

Local `.dat` files can contain a Selig-format outline that starts and ends at the trailing edge or Lednicer-format upper and lower surfaces with a point-count row. Each coordinate row contains an X and Y value, and the optional first line names the airfoil. Opening the file sets **Fit points** to the number of coordinate rows. You can edit that value before creating or updating the spline. FusionFoil stores a copy of the coordinates with the spline, so **Auto-update** and **Compute All** still work if the source file moves. To apply changes made to the file, reopen it in **Update** mode.

Database and local profiles use the leading edge and trailing-edge midpoint as chord anchors. **Taper trailing edge** blends the two surfaces to the trailing point and is enabled by default. Clear it when the blunt edge is part of the intended profile. Existing airfoils keep their saved tail treatment. To taper an existing spline, select it in **Update** mode and enable **Taper trailing edge**.

## Develop locally

[FusionFoil.py](FusionFoil.py) exposes Fusion's `run` and `stop` hooks and passes the root manifest to [lifecycle.py](Source/lifecycle.py). [database.py](Source/airfoil/database.py) reads the UIUC coordinates, and [profiles.py](Source/airfoil/profiles.py) samples normalized sections. [sketch.py](Source/airfoil/sketch.py) places those sections on a chord and edits splines. [settings.py](Source/airfoil/settings.py) resolves expressions and saves settings, [dialog.py](Source/airfoil/dialog.py) handles the Airfoil command, and [session.py](Source/airfoil/session.py) handles automatic refresh and **Compute All**.

The Fusion API (`adsk`) is provided by Autodesk Fusion. Run these checks from the repository root to check Python syntax and validate the manifest outside Fusion.

```sh
python -m compileall -q FusionFoil.py Source
python -m json.tool FusionFoil.manifest
python -m unittest discover -s tests
```

To verify changes in Fusion, create an airfoil with **Fixed spline** enabled and **Auto-update** off, change the chord dimension, finish the sketch, and run **Compute All**. Check that the spline follows the updated chord points and stays fixed. Repeat with **Auto-update** enabled and check that the spline refreshes after the dimension edit and stays fixed. Select the spline in **Update** mode, clear **Fixed spline**, and check that applying the update leaves the spline unfixed.
