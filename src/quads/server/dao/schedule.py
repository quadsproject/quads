from datetime import datetime, timedelta
from typing import List, Optional, Type

from sqlalchemy import Boolean, and_, extract, func
from sqlalchemy.dialects.postgresql import array_agg
from sqlalchemy.orm import joinedload

from quads.server.dao.assignment import AssignmentDao
from quads.server.dao.baseDao import (
    OPERATORS,
    BaseDao,
    EntryNotFound,
    InvalidArgument,
    SQLError,
)
from quads.server.dao.cloud import CloudDao
from quads.server.dao.host import HostDao
from quads.server.models import Assignment, Cloud, Host, MoveStatus, Schedule, db


class ScheduleDao(BaseDao):
    @staticmethod
    def _validate_range(start, end) -> None:
        if start is None or end is None or start >= end:
            raise InvalidArgument("Invalid date range for start or end, start must be before end")

    @classmethod
    def create_schedule(cls, start: datetime, end: datetime, assignment: Assignment, host: Host) -> Schedule:
        cls._validate_range(start, end)
        _schedule_obj = Schedule(start=start, end=end, assignment=assignment, host=host)
        db.session.add(_schedule_obj)
        cls.safe_commit()
        return _schedule_obj

    @classmethod
    def create_schedules(cls, schedules: list, commit: bool = True) -> List[Schedule]:
        """
        Adds multiple schedules at once and commits them in a single transaction.

        :param schedules: list of (start, end, assignment, host) tuples
        :param commit: commit the transaction when True (default)
        :return: list of created Schedule objects
        """
        for start, end, _assignment, _host in schedules:
            cls._validate_range(start, end)
        _schedule_objs = [
            Schedule(start=start, end=end, assignment=assignment, host=host)
            for start, end, assignment, host in schedules
        ]
        for _schedule_obj in _schedule_objs:
            db.session.add(_schedule_obj)
        if commit:
            cls.safe_commit()
        return _schedule_objs

    @classmethod
    def update_schedule(cls, sched_id: int, **kwargs) -> Schedule:
        """
        Updates a host in the database.

        :param sched_id: str: Identify the schedule to be updated to
        :param hostname: str: Identify the host to be updated to
        :param start: datetime: Pass a string with the schedule start date
        :param end: datetime: Pass a string with the schedule end date
        :param build_start: datetime: Pass a string with the schedule start build date
        :param build_end: datetime: Pass a string with the schedule end build date

        :return: The updated schedule
        """
        schedule = cls.get_schedule(sched_id)
        if not schedule:  # pragma: no cover
            raise EntryNotFound

        for key, value in kwargs.items():
            if key == "hostname":
                host = HostDao.get_host(value)
                if not host:
                    raise EntryNotFound
                setattr(schedule, key, host)
                continue

            if hasattr(schedule, key):
                setattr(schedule, key, value)
            else:
                raise InvalidArgument(f"{key} is not a valid field.")

        cls._validate_range(schedule.start, schedule.end)

        result = cls.safe_commit()

        if not result:  # pragma: no cover
            raise SQLError("Failed to update schedule")

        return schedule

    @classmethod
    def remove_schedule(cls, schedule_id: int) -> None:
        _schedule_obj = cls.get_schedule(schedule_id)
        if not _schedule_obj:  # pragma: no cover
            raise EntryNotFound
        db.session.delete(_schedule_obj)
        cls.safe_commit()
        return

    @staticmethod
    def get_schedules() -> List[Schedule]:
        schedules = db.session.query(Schedule).order_by(Schedule.id).all()
        return schedules

    @staticmethod
    def get_schedule(schedule_id: int) -> Schedule:
        schedule = db.session.query(Schedule).filter(Schedule.id == schedule_id).first()
        return schedule

    @staticmethod
    def get_expiring_schedules() -> List[Schedule]:
        now = datetime.now()
        cutoff = now + timedelta(days=7)

        query = (
            db.session.query(Schedule)
            .join(Assignment)
            .join(Host)
            .filter(
                Assignment.active.is_(True),
                Host.broken.is_(False),
                Host.retired.is_(False),
                Schedule.start <= now,
                Schedule.end > now,
                Schedule.end <= cutoff,
            )
            .order_by(Schedule.end.asc())
        )
        return list(query.all())

    @staticmethod
    def get_future_schedules(host: Host = None, cloud: Cloud = None) -> List[Schedule]:
        now = datetime.now()
        query = db.session.query(Schedule).filter(Schedule.start >= now)
        if host:
            query = query.filter(Schedule.host == host)
        if cloud:
            assignments = AssignmentDao.get_all_cloud_assignments(cloud)
            query = query.join(Assignment).filter(Assignment.id.in_((ass.id for ass in assignments)))
        future_schedules = query.all()
        return future_schedules

    @staticmethod
    def get_average_build_delta() -> timedelta | None:
        result = (
            db.session.query(func.avg(extract("epoch", Schedule.build_end) - extract("epoch", Schedule.build_start)))
            .filter(Schedule.build_start.isnot(None), Schedule.build_end.isnot(None))
            .scalar()
        )
        if result is None:
            return None
        return timedelta(seconds=float(result))

    @staticmethod
    def filter_schedule_dict(data: dict) -> List[Schedule]:
        filter_tuples = []
        date_fields = ["start", "end", "build_start", "build_end"]
        group_by = None
        for k, value in data.items():
            operator = "=="
            fields = k.split(".")
            if len(fields) > 2:
                raise InvalidArgument(f"Too many arguments: {fields}")

            first_field = fields[0]
            field_name = fields[-1]
            if "__" in k:
                op = f"__{k.split('__')[-1]}"
                operator = OPERATORS.get(op)
                if not operator:
                    raise InvalidArgument(f"{op} is not a valid operator.")
                if first_field == field_name:
                    first_field = field_name[: field_name.index(op)]
                field_name = field_name[: field_name.index(op)]
                if operator == "in":
                    value = value.split(",")

            if value and isinstance(value, str) and value.lower() == "none":
                value = None

            if fields[0].lower() == "group_by":
                first_field = value
                group_by = value
                k = value
            field = Schedule.__mapper__.attrs.get(first_field)
            if not field:
                raise InvalidArgument(f"{k} is not a valid field.")
            try:
                if type(field.columns[0].type) is Boolean:
                    value = value.lower() in ["true", "y", 1, "yes"]
            except AttributeError:
                if first_field.lower() == "host":
                    host = HostDao.get_host(value)
                    if not host:
                        raise EntryNotFound(f"Host not found: {value}")
                    value = host
                    field_name = first_field

            if first_field in date_fields:
                try:
                    if value and isinstance(value, str):
                        value = datetime.strptime(value, "%Y-%m-%dT%H:%M")
                except ValueError:
                    raise InvalidArgument(f"Invalid date format for {first_field}: {value}")

            if fields[0].lower() != "group_by":
                filter_tuples.append(
                    (
                        field_name,
                        operator,
                        value,
                    )
                )
        try:
            _schedules = ScheduleDao.create_query_select(
                Schedule, filters=filter_tuples, group_by=group_by, order_by=Schedule.id.asc()
            )
        except Exception as e:
            raise InvalidArgument(str(e))
        return _schedules

    @staticmethod
    def filter_schedules(
        start: datetime = None,
        end: datetime = None,
        host: str = None,
        cloud: str = None,
    ) -> List[Type[Schedule]]:
        query = db.session.query(Schedule)
        if start:
            if isinstance(start, str):
                try:
                    start_date = datetime.strptime(start, "%Y-%m-%dT%H:%M")
                    start = start_date
                except ValueError:
                    raise InvalidArgument(
                        "start argument must be a datetime object or a correct datetime format string"
                    )
            elif not isinstance(start, datetime):
                raise InvalidArgument("start argument must be a datetime object")
            query = query.filter(Schedule.start >= start)
        if end:
            if isinstance(end, str):
                try:
                    end_date = datetime.strptime(end, "%Y-%m-%dT%H:%M")
                    end = end_date
                except ValueError:
                    raise InvalidArgument("end argument must be a datetime object or a correct datetime format string")
            elif not isinstance(end, datetime):
                raise InvalidArgument("end argument must be a datetime object")
            query = query.filter(Schedule.end <= end)
        if host:
            if not isinstance(host, str):
                raise InvalidArgument("host argument must be a str object")
            query = query.filter(Schedule.host.has(name=host))
        if cloud:
            if not isinstance(cloud, str):
                raise InvalidArgument("cloud argument must be a str object")
            cloud_obj = CloudDao.get_cloud(cloud)
            query = query.filter(Schedule.assignment.has(cloud_id=cloud_obj.id))
        filter_schedules = query.all()
        return filter_schedules

    @staticmethod
    def get_current_schedule(
        date: datetime = None,
        host: Host = None,
        cloud: Cloud = None,
        assignment_id: int = None,
        include_inactive: bool = False,
    ) -> List[Type[Schedule]]:
        query = db.session.query(Schedule)
        if not include_inactive:
            query = query.join(Assignment).filter(Assignment.active.is_(True))
        elif cloud or assignment_id:
            query = query.join(Assignment)
        if host:
            query = query.filter(Schedule.host == host)
        if cloud:
            query = query.filter(Assignment.cloud == cloud)
        if not date:
            date = datetime.now()
        query = query.filter(and_(Schedule.start <= date, Schedule.end > date))
        if assignment_id:
            query = query.filter(Assignment.id == assignment_id)

        current_schedule = query.all()
        return current_schedule

    @staticmethod
    def get_utilization_stats(start: datetime, end: datetime) -> dict:
        days = (end - start).days or 1

        overlap_days = (
            func.extract(
                "epoch",
                func.least(Schedule.end, end) - func.greatest(Schedule.start, start),
            )
            / 86400.0
        )
        scheduled_count = (
            db.session.query(func.coalesce(func.sum(overlap_days), 0))
            .join(Host, Schedule.host_id == Host.id)
            .filter(
                and_(
                    Schedule.start < end,
                    Schedule.end > start,
                    Host.retired.is_(False),
                    Host.broken.is_(False),
                )
            )
            .scalar()
        )

        total_schedules = (
            db.session.query(func.count(Schedule.id)).filter(and_(Schedule.start < end, Schedule.end > start)).scalar()
        )

        hosts = (
            db.session.query(func.count(Host.id))
            .filter(and_(Host.retired.is_(False), Host.broken.is_(False)))
            .scalar()
        )

        return {
            "scheduled_count": int(scheduled_count),
            "days": days,
            "hosts": hosts,
            "schedules": total_schedules,
        }

    @staticmethod
    def get_hosts_range_schedules(start: datetime = None, end: datetime = None):
        now = datetime.now()
        _start = start if start else now
        _end = end if end else now
        hosts_schedules = (
            db.session.query(
                Host.name,
                func.coalesce(
                    array_agg(
                        func.json_build_object(
                            "id",
                            Schedule.id,
                            "assignment_id",
                            Schedule.assignment_id,
                            "start",
                            Schedule.start,
                            "end",
                            Schedule.end,
                            "cloud",
                            Cloud.name,
                            "description",
                            Assignment.description,
                            "owner",
                            Assignment.owner,
                            "ticket",
                            Assignment.ticket,
                        )
                    ),
                    [],
                ),
            )
            .outerjoin(Schedule, Host.id == Schedule.host_id)
            .outerjoin(Assignment, Schedule.assignment_id == Assignment.id)
            .outerjoin(Cloud, Assignment.cloud_id == Cloud.id)
            .filter(Schedule.start < _end, Schedule.end > _start)
            .group_by(Host.name)
            .all()
        )
        return hosts_schedules

    @staticmethod
    def ss_model_overlap_hosts(
        model: str, start: datetime, end: datetime, exclude_schedule_id: Optional[int] = None
    ) -> set:
        # ponytail: Assignment.active excludes a terminated assignment's lingering
        # future-dated rows from this count (terminate_assignment only rewinds
        # current-window rows; schedules are permanent cloud history and are never
        # truncated). is_host_available has no active filter, so such a row still
        # blocks its own host - the model can be oversubscribed by one host per
        # lingering row. Accepted trade-off: the consistent fix is truncating future
        # rows on terminate, which is pre-existing behavior and out of scope here.
        query = (
            db.session.query(func.distinct(Schedule.host_id))
            .join(Host, Schedule.host_id == Host.id)
            .join(Assignment, Schedule.assignment_id == Assignment.id)
            .filter(
                Host.model == model,
                Host.retired.is_(False),
                Host.broken.is_(False),
                Assignment.is_self_schedule.is_(True),
                Assignment.active.is_(True),
                Schedule.start < end,
                Schedule.end > start,
            )
        )
        if exclude_schedule_id is not None:
            query = query.filter(Schedule.id != exclude_schedule_id)
        return {row[0] for row in query.all()}

    @staticmethod
    def count_ss_schedules_by_model_overlap(
        model: str, start: datetime, end: datetime, exclude_schedule_id: Optional[int] = None
    ) -> int:
        return len(ScheduleDao.ss_model_overlap_hosts(model, start, end, exclude_schedule_id))

    @staticmethod
    def is_host_available(hostname, start, end, exclude=None) -> bool:
        _host = HostDao.get_host(hostname)

        if not _host:
            return False
        if _host.broken or _host.retired:
            return False
        query = db.session.query(Schedule)
        query = query.filter(Schedule.host == _host)
        if exclude:
            query = query.filter(Schedule.id != exclude)
        results = query.all()
        if start == end:
            # Zero-length (point) query: a host is unavailable at an instant only
            # when a schedule covers it, [s, e). The interval checks below use
            # end <= result.end, which would reject the instant at result.end.
            return not any(result.start <= start < result.end for result in results)
        for result in results:
            if result.start <= start < result.end:
                return False
            if result.start < end <= result.end:
                return False
            if start < result.start and end > result.end:
                return False

        return True

    @classmethod
    def update_move_status(
        cls,
        schedule_id: int,
        move_status: Optional[str] = None,
        move_message: Optional[str] = None,
        move_error: Optional[str] = None,
    ) -> Schedule:
        schedule = cls.get_schedule(schedule_id)
        if not schedule:
            raise EntryNotFound
        if move_status is not None:
            schedule.move_status = move_status
            if move_status in (MoveStatus.COMPLETED.value, MoveStatus.FAILED.value):
                schedule.build_end = datetime.now()
        if move_message is not None:
            schedule.move_message = move_message
        if move_error is not None:
            schedule.move_error = move_error
        cls.safe_commit()
        return schedule

    @classmethod
    def start_move_batch(cls, hostnames: list) -> dict:
        result = {}
        now = datetime.now()
        for hostname in hostnames:
            host = HostDao.get_host(hostname)
            if not host:
                raise EntryNotFound
            schedules = cls.get_current_schedule(host=host)
            if not schedules:
                # Reclaim moves (host returning to its default cloud after the
                # schedule ends) have no current schedule to track; skip.
                continue
            schedule = schedules[0]
            schedule.move_status = "pending"
            # Keep move_message/move_error across retries: the iDRAC cold-reset
            # gate counts strikes in move_message, and the progress UI shows
            # the last failure until this run updates it.
            schedule.move_source_cloud = host.cloud.name
            schedule.build_start = now
            result[hostname] = schedule.id
        cls.safe_commit()
        return result

    @classmethod
    def get_active_moves(cls, cloud: str = None, status: str = None, owner: str = None) -> List[Schedule]:
        now = datetime.now()
        # In-flight move tracking, not occupancy: end stays inclusive so a move
        # pending at its schedule end can finish. Do not change to end > now.
        query = (
            db.session.query(Schedule)
            .options(
                joinedload(Schedule.host).load_only(Host.name),
                joinedload(Schedule.assignment).joinedload(Assignment.cloud),
            )
            .filter(Schedule.move_status.isnot(None))
            .filter(Schedule.move_status != "completed")
            .filter(Schedule.end >= now)
        )
        if cloud or owner:
            query = query.join(Assignment)
        if cloud:
            query = query.join(Cloud).filter(Cloud.name == cloud)
        if status:
            query = query.filter(Schedule.move_status == status)
        if owner:
            query = query.filter(Assignment.owner == owner)
        return query.all()

    @classmethod
    def get_active_move_by_hostname(cls, hostname: str, owner: str = None) -> Optional[Schedule]:
        now = datetime.now()
        # Same inclusive end intent as get_active_moves; see comment there.
        query = (
            db.session.query(Schedule)
            .join(Host, Schedule.host_id == Host.id)
            .options(
                joinedload(Schedule.host).load_only(Host.name),
                joinedload(Schedule.assignment).joinedload(Assignment.cloud),
            )
            .filter(Host.name == hostname)
            .filter(Schedule.move_status.isnot(None))
            .filter(Schedule.move_status != "completed")
            .filter(Schedule.end >= now)
            .order_by(Schedule.id.desc())
        )
        if owner:
            query = query.join(Assignment).filter(Assignment.owner == owner)
        return query.first()
