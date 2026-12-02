import React from "react";
import { Navigate } from "react-router-dom";

/** The administrator dashboard is the Home page; /admin simply points there. */
export default function AdminHome() {
  return <Navigate to="/" replace />;
}
