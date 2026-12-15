"""A design converted with its frame: the working menu takes the drawn sidebar's place, the drawn top
bar stays, and nothing changes where the sidebar cannot be found for certain."""
from services.drawn import project

SHELL = '''"use client";
import type * as React from "react";
import Badge from "./Badge";

export type DrawnShellProps = {
  person: { name: string };
  children?: React.ReactNode;
  controls?: React.ReactNode;
};

export default function DrawnShell(props: DrawnShellProps) {
  return (
    <div className="flex flex-row">
      <div className="w-[248px]" data-layer="Sidebar">
        <p>Home</p>
        <p>MY CAREER</p>
        <p>My Jobs</p>
      </div>
      <div className="flex flex-col">
        <div data-layer="Top bar"><p>{props.person.name}</p></div>
        <main>{props.children}</main>
      </div>
    </div>
  );
}
'''
LABELS = ["Home", "MY CAREER", "My Jobs"]


def test_the_working_menu_stands_where_the_sidebar_was_drawn():
    out = project.rail_in_shell(SHELL, LABELS)
    assert out is not None
    assert '<DrawnRail role={props.role} footer={props.controls} />' in out
    assert ">Home<" not in out and 'data-layer="Sidebar"' not in out
    assert 'data-layer="Top bar"' in out and "{props.children}" in out          # the top bar and the page stay
    assert 'import DrawnRail from "@/components/DrawnRail";' in out
    assert "export type DrawnShellProps = {\n  role?: string;" in out


def test_a_first_element_that_is_not_this_menu_is_left_as_drawn():
    assert project.rail_in_shell(SHELL, ["Dashboard", "Reports", "People"]) is None
    assert project.rail_in_shell(SHELL, ["Home"]) is None                      # too little to be sure


def test_a_frame_with_no_sidebar_first_is_left_as_drawn():
    top_first = SHELL.replace('<div className="w-[248px]" data-layer="Sidebar">', '<div className="h-[72px]" data-layer="Top">')
    assert project.rail_in_shell(top_first.replace("<p>Home</p>", ""), LABELS) is None
