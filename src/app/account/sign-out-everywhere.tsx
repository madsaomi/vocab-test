"use client";

import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogClose, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader,
  AlertDialogPopup, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { clearUserCacheAndDrafts } from "@/lib/offline-drafts";
import { signOutEverywhere } from "../actions";

/** Ending every session is irreversible for the user's other devices, so it asks first. */
export function SignOutEverywhere() {
  return <AlertDialog>
    <AlertDialogTrigger render={<Button type="button" variant="ghost" className="w-full text-destructive hover:text-destructive sm:w-auto" />}>
      Выйти на всех устройствах
    </AlertDialogTrigger>
    <AlertDialogPopup>
      <AlertDialogHeader>
        <AlertDialogTitle>Выйти на всех устройствах?</AlertDialogTitle>
        <AlertDialogDescription className="text-base">
          Сессии на телефоне, планшете и других компьютерах завершатся. Чтобы продолжить занятия, нужно будет войти снова.
        </AlertDialogDescription>
      </AlertDialogHeader>
      <AlertDialogFooter>
        <AlertDialogClose render={<Button type="button" variant="outline" />}>Отмена</AlertDialogClose>
        <form
          action={async () => {
            await clearUserCacheAndDrafts();
            await signOutEverywhere();
          }}
        >
          <Button variant="destructive" className="w-full bg-destructive text-white hover:bg-destructive/90 dark:bg-destructive dark:text-background">Выйти везде</Button>
        </form>
      </AlertDialogFooter>
    </AlertDialogPopup>
  </AlertDialog>;
}
