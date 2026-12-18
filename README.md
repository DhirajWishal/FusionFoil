# FusionFoil

FusionFoil is an Autodesk Fusion add-in that creates airfoil splines from two sketch points. It supports NACA 4-digit sections and the MH 60 profile. The add-in can refresh airfoils after parameter changes and when you run **Compute All**.

## Install the add-in

1. In Fusion, open **Utilities → Scripts and Add-Ins** and create a Python add-in named `FusionFoil`. Stop it if it is running.
2. Copy [FusionFoil.py](Source/FusionFoil.py), the entire [airfoil package](Source/airfoil), and [FusionFoil.manifest](FusionFoil.manifest) into the add-in folder Fusion created. Keep the two files and the `airfoil` folder next to each other.
3. Run **FusionFoil** from the **Add-Ins** tab. Enable **Run on Startup** if you want it to start with Fusion.

To run FusionFoil as a one-off script, create a Python script named `FusionFoil`, copy in `FusionFoil.py` and the `airfoil` folder, and keep Fusion's generated script manifest. Start the script while editing a sketch. Automatic updates and **Compute All** integration require the add-in.

## Create and update an airfoil

1. Edit a sketch with two distinct points marking the leading and trailing edges. The endpoints of a dimensioned construction line work well.
2. Choose **Sketch → Create → Airfoil**, select the chord points, and set the profile and fit point count.
3. Enable **Auto-update** to refresh the airfoil after its inputs change and Fusion returns to Select. While you edit a sketch, automatic refresh is limited to that sketch.
4. With the add-in running, run **Compute All** to check the airfoils in the active design, including those with **Auto-update** disabled. Finish any active sketch edit first to refresh the entire design in one pass.

## Develop locally

[FusionFoil.py](Source/FusionFoil.py) contains Fusion's `run` and `stop` entry points. [profiles.py](Source/airfoil/profiles.py) samples normalized sections and runs without Fusion. [sketch.py](Source/airfoil/sketch.py) places those sections on a chord and edits splines. [settings.py](Source/airfoil/settings.py) resolves expressions and saves settings, [dialog.py](Source/airfoil/dialog.py) handles the Airfoil command, and [session.py](Source/airfoil/session.py) handles automatic refresh and **Compute All**.

The Fusion API (`adsk`) is provided by Autodesk Fusion. Run these checks from the repository root to check Python syntax and validate the manifest outside Fusion.

```sh
python -m compileall -q Source
python -m json.tool FusionFoil.manifest
```

To verify changes in Fusion, create an airfoil with **Auto-update** off, change the chord dimension, finish the sketch, and run **Compute All**. Check that the spline follows the updated chord points. Repeat with **Auto-update** enabled and check that the spline refreshes after the dimension edit.
